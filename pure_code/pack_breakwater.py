"""Package the browser edition with local media. Does not open a renderer or network."""
from pathlib import Path
import json, subprocess, tempfile, zipfile
from siege_plan import ROWS, CUTS, KINDS, cues

base = Path(__file__).resolve().parent
out = base / 'output' / 'Breakwater'


def timeline():
    t = 0
    west_cursor = 0
    shots = []
    for duration, name, speaker, line, *_ in ROWS:
        s = dict(start=t, dur=duration)
        if name in CUTS:
            z, i, m, caption, title = CUTS[name]
            s.update(
                zone=z,
                index=i,
                mode=m,
                line=line or caption,
                title=title,
                duel=m in KINDS,
                hits=cues(m, duration, z * 10 + i),
            )
        else:
            s.update(west=west_cursor, rate=1, speaker=speaker, line=line)
            west_cursor += duration
        shots.append(s)
        t += duration
    assert t == 600
    return shots


def build_west_reel():
    import imageio_ffmpeg
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    film = out / 'film.mp4'
    reuse_path = out / 'film.reuse.json'
    if not film.is_file() or not reuse_path.is_file():
        raise FileNotFoundError('Missing rendered film.mp4 or film.reuse.json in output/Breakwater')
    reuse_doc = json.loads(reuse_path.read_text(encoding='utf8'))
    clips_dir = base / 'output' / 'clips'
    west_clips = [clips_dir / (c['id'] + '.mp4') for c in reuse_doc['clips'] if c['shot'] not in CUTS]
    if not west_clips:
        raise ValueError('No west insert clips found in film.reuse.json')

    subprocess.run([
        ff, '-y', '-v', 'error', '-i', str(film),
        '-vn', '-c:a', 'copy', '-movflags', 'faststart', str(out / 'Breakwater.m4a'),
    ], check=True)
    subprocess.run([
        ff, '-y', '-v', 'error', '-ss', '0', '-t', '56', '-i', str(film),
        '-c', 'copy', '-movflags', 'faststart', str(out / 'Breakwater-Opening.mp4'),
    ], check=True)

    with tempfile.TemporaryDirectory(dir=out) as tmp:
        manifest = Path(tmp) / 'west_concat.txt'
        manifest.write_text(''.join(f"file '{p.as_posix()}'\n" for p in west_clips), encoding='utf8')
        subprocess.run([
            ff, '-y', '-v', 'error', '-f', 'concat', '-safe', '0', '-i', str(manifest),
            '-c:v', 'libx264', '-preset', 'fast', '-crf', '18',
            '-g', '24', '-keyint_min', '24', '-sc_threshold', '0',
            '-pix_fmt', 'yuv420p', '-an', '-movflags', 'faststart',
            str(out / 'Breakwater-West.mp4'),
        ], check=True)


if __name__ == '__main__':
    build_west_reel()
    html = (base / 'breakwater.html').read_text(encoding='utf-8-sig')
    html = html.replace('/*TIMELINE*/[]', json.dumps(timeline(), ensure_ascii=False))
    (out / 'Breakwater.html').write_text(html, encoding='utf8')
    with zipfile.ZipFile(out / 'Breakwater-10min.zip', 'w') as z:
        for file in (out / 'Breakwater.html', out / 'Breakwater.m4a', out / 'Breakwater-Opening.mp4', out / 'Breakwater-West.mp4'):
            z.write(file, file.name)
    print((out / 'Breakwater-10min.zip').stat().st_size)
