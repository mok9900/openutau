# Build a synthetic, non-song voicebank for a real engine smoke test.
# No user samples or song material are stored in the repository.
import math, struct, wave, pathlib, sys, zipfile, os, json, shutil
root=pathlib.Path(sys.argv[1]).resolve()
out=pathlib.Path(sys.argv[2]).resolve()
root.mkdir(parents=True,exist_ok=True)
out.parent.mkdir(parents=True,exist_ok=True)
if len(sys.argv)>3:
    # An input bundle contains a .ustx and a complete singer directory or one singer ZIP.
    # ZIP filenames from Windows legacy encodings are decoded as CP932.
    def safe_extract(src,dest):
        with zipfile.ZipFile(src,metadata_encoding="cp932") as z:
            for f in z.infolist():
                p=(dest/f.filename).resolve()
                if not p.is_relative_to(dest.resolve()): raise ValueError("unsafe zip path")
                if f.is_dir(): p.mkdir(parents=True,exist_ok=True); continue
                p.parent.mkdir(parents=True,exist_ok=True)
                with z.open(f) as i,p.open("wb") as o: shutil.copyfileobj(i,o)
    staging=out.parent/"private_inputs"
    staging.mkdir(exist_ok=True)
    safe_extract(sys.argv[3],staging)
    projects=list(staging.rglob("*.ustx"))
    if len(projects)!=1: raise ValueError("Expected exactly one USTX")
    banks=list(staging.rglob("character.txt"))
    if not banks:
        archives=list(staging.rglob("*.zip"))
        if len(archives)!=1: raise ValueError("Expected a single nested singer ZIP")
        folder=staging/"extracted";folder.mkdir(exist_ok=True)
        safe_extract(archives[0],folder)
        banks=list(folder.rglob("character.txt"))
    if len(banks)!=1: raise ValueError("Expected exactly one singer")
    target=root/"Hatsune Miku VCV"
    shutil.copytree(banks[0].parent,target,dirs_exist_ok=True)
    shutil.copyfile(projects[0],out)
    print("Private inputs installed; source files not published.")
else:
    bank=root/"SmokeBank";bank.mkdir(exist_ok=True)
    (bank/"character.txt").write_text("name=SmokeBank\n",encoding="ascii")
    (bank/"character.yaml").write_text("text_file_encoding: utf-8\n",encoding="utf-8")
    (bank/"oto.ini").write_text("a.wav=- あ,0,100,-650,70,30\na.wav=a あ,0,100,-650,70,30\na.wav=あ,0,100,-650,70,30\n",encoding="utf-8")
    rate=44100
    with wave.open(str(bank/"a.wav"),"wb") as f:
        f.setparams((1,2,rate,0,"NONE","not compressed"))
        f.writeframes(b"".join(struct.pack("<h",int(11000*min(1,i/500,(rate-i)/500)*(math.sin(2*math.pi*261.6256*i/rate)+0.35*math.sin(4*math.pi*261.6256*i/rate))/1.35)) for i in range(rate)))
    # JSON is a valid YAML subset. Four original test notes, not the song.
    out.write_text(json.dumps({"name":"Engine smoke test","ustx_version":"0.6","tempos":[{"position":0,"bpm":120}],"time_signatures":[{"bar_position":0,"beat_per_bar":4,"beat_unit":4}],"tracks":[{"singer":"SmokeBank","phonemizer":"OpenUtau.Plugin.Builtin.KOtoJAPhonemizer","renderer_settings":{"renderer":"WORLDLINE-R"},"track_name":"Smoke","volume":0,"pan":0}],"voice_parts":[{"name":"Synthetic sample","track_no":0,"position":0,"duration":1920,"notes":[{"position":480*i,"duration":480,"tone":60+i,"lyric":"아","pitch":{"data":[{"x":-25,"y":0,"shape":"io"},{"x":25,"y":0,"shape":"io"}],"snap_first":True},"vibrato":{"length":0,"period":175,"depth":25,"in":10,"out":20,"shift":0,"drift":0,"vol_link":0},"phoneme_expressions":[],"phoneme_overrides":[]} for i in range(4)]}],"wave_parts":[]},ensure_ascii=False),encoding="utf-8")
    print("Synthetic four-note test prepared.")
