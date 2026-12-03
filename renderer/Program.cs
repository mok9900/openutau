using System;
using System.Collections.Concurrent;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using NAudio.Wave;
using OpenUtau.Core;
using OpenUtau.Core.Format;
using OpenUtau.Core.Render;
using OpenUtau.Classic;
using OpenUtau.Core.Ustx;
using Serilog;

sealed class Pump : SynchronizationContext {
    readonly BlockingCollection<(SendOrPostCallback,object?)> queue = new();
    public override void Post(SendOrPostCallback d, object? state) => queue.Add((d,state));
    public void Tick() { if(queue.TryTake(out var item,50)) item.Item1(item.Item2); }
    public void Until(Func<bool> done, TimeSpan timeout) {
        var end=DateTime.UtcNow+timeout;
        while(!done()) {
            if(DateTime.UtcNow>end) throw new TimeoutException("OpenUtau callback or rendering timeout");
            Tick();
        }
    }
}
static class Program {
    static int Main(string[] args) {
        try {
            if(args.Length!=2) throw new ArgumentException("usage: Renderer project.ustx output.wav");
            Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
            Log.Logger=new LoggerConfiguration().MinimumLevel.Information().WriteTo.Sink(new SummarySink()).CreateLogger();
            var context=new Pump();
            SynchronizationContext.SetSynchronizationContext(context);
            var scheduler=TaskScheduler.FromCurrentSynchronizationContext();
            DocManager.Inst.PostOnUIThread=a=>context.Post(_=>a(),null);
            Console.WriteLine("stage=initialize_doc");
            DocManager.Inst.Initialize(Thread.CurrentThread,scheduler);
            Console.WriteLine("stage=initialize_singers");
            SingerManager.Inst.Initialize();
            Console.WriteLine("stage=initialize_tools");
            ToolsManager.Inst.Initialize();
            Console.WriteLine("stage=load_project");
            var project=Ustx.Load(Path.GetFullPath(args[0]));
            Console.WriteLine("stage=activate_project");
            DocManager.Inst.ExecuteCmd(new LoadProjectNotification(project));
            foreach(var t in project.tracks) {
                if(t.Singer==null || !t.Singer.Found) throw new InvalidOperationException("Singer not found");
                t.Singer.EnsureLoaded();
                if(!t.Singer.Loaded) throw new InvalidOperationException("Singer failed to load");
                if(t.Phonemizer.GetType().FullName!="OpenUtau.Plugin.Builtin.KOtoJAPhonemizer")
                    throw new InvalidOperationException("Expected Korean-to-Japanese phonemizer");
                if(t.RendererSettings.renderer!="WORLDLINE-R") throw new InvalidOperationException("Expected WORLDLINE-R");
            }
            var parts=project.parts.OfType<UVoicePart>().ToArray();
            if(parts.Length==0) throw new InvalidOperationException("No voice parts");
            Console.WriteLine("stage=validate");
            project.ValidateFull();
            context.Until(()=>parts.All(p=>p.PhonemesUpToDate && p.phonemes.Count>0),TimeSpan.FromMinutes(5));
            var notes=parts.Sum(p=>p.notes.Count);
            var phonemes=parts.Sum(p=>p.phonemes.Count);
            var errors=parts.Sum(p=>p.phonemes.Count(x=>x.Error));
            Console.WriteLine($"notes={notes} phonemes={phonemes} phoneme_errors={errors}");
            var auditPath=Environment.GetEnvironmentVariable("OPENUTAU_NOTE_AUDIT");
            if(!string.IsNullOrWhiteSpace(auditPath)) {
                var noteAudit=parts.SelectMany((p,partIndex)=>p.notes.Select((n,noteIndex)=>new {
                    id=$"{partIndex}:{noteIndex}", track=p.trackNo, part=partIndex,
                    lyric=n.lyric, start_ms=n.PositionMs, end_ms=n.EndMs, tone=n.tone,
                    extension=n.Extends!=null, note_error=n.Error, overlap=n.OverlapError,
                    phones=p.phonemes.Where(x=>ReferenceEquals(x.Parent,n)).Select(x=>new {
                        raw=x.rawPhoneme, mapped=x.phonemeMapped, start_ms=x.PositionMs,
                        duration_ms=x.DurationMs, preutter_ms=x.preutter, overlap_ms=x.overlap, error=x.Error
                    }).ToArray()
                })).ToArray();
                File.WriteAllText(Path.GetFullPath(auditPath),JsonSerializer.Serialize(noteAudit));
                Console.WriteLine($"note_audit_records={noteAudit.Length}");
            }
            if(errors>0) throw new InvalidOperationException("Phoneme validation failed; no final WAV produced.");
            var rendering=PlaybackManager.Inst.RenderMixdown(project,Path.GetFullPath(args[1]));
            context.Until(()=>rendering.IsCompleted,TimeSpan.FromMinutes(25));
            rendering.GetAwaiter().GetResult();
            var path=Path.GetFullPath(args[1]);
            using(var reader=new WaveFileReader(path)) {
                if(reader.TotalTime.TotalSeconds<0.3) throw new InvalidOperationException("WAV too short");
                var sample=reader.ToSampleProvider();
                var buf=new float[8192]; int n; double max=0, energy=0; long count=0;
                while((n=sample.Read(buf,0,buf.Length))>0) {
                    for(int i=0;i<n;i++){max=Math.Max(max,Math.Abs(buf[i]));energy+=buf[i]*buf[i];}
                    count+=n;
                }
                double rms=Math.Sqrt(energy/Math.Max(1,count));
                Console.WriteLine($"seconds={reader.TotalTime.TotalSeconds:F3} rate={reader.WaveFormat.SampleRate} peak={max:F6} rms={rms:F6}");
                if(max<0.001 || rms<0.0001 || !double.IsFinite(rms)) throw new InvalidOperationException("Silent or invalid WAV");
            }
            return 0;
        } catch(Exception e) { Console.Error.WriteLine(Environment.GetEnvironmentVariable("OPENUTAU_DIAGNOSTIC")=="1" ? e.ToString() : e.GetType().Name);return 1; }
        finally { Log.CloseAndFlush(); }
    }
}
sealed class SummarySink : Serilog.Core.ILogEventSink {
    // Never log private filenames, lyrics, or URLs in the public Actions log.
    public void Emit(Serilog.Events.LogEvent e) {
        if(e.Level>=Serilog.Events.LogEventLevel.Error) Console.Error.WriteLine(Environment.GetEnvironmentVariable("OPENUTAU_DIAGNOSTIC")=="1" ? e.RenderMessage()+"\n"+e.Exception?.ToString() : "OpenUtau engine error ("+(e.Exception?.GetType().Name??"no exception")+")");
    }
}
