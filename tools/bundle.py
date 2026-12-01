#!/usr/bin/env python3
"""Zip one shot's media for a single Drive upload (docs/CONVENTIONS.md §9).

  python3 tools/bundle.py out/<project>/<id> --shot s03 [--episode-dir projects/<project>/<episode folder>]
                          [--with-film] [--with-turntables] [--with-frames]

<id> is ep<NN> (episode folder ep<NN>-<slug>) or, for a project split into books, q<NN>t<NN> (episode folder
q<NN>-t<NN>-<slug>); docs/CONVENTIONS.md §2, tools/episode_id.py.

The zip holds every file under plates/ and clips/ whose name contains `_s03_`, the prompts.csv rows for
that shot (header kept) and the anchors.json entries for that shot's files, if those files exist. It is
written to out/<project>/<id>/bundles/<id>_s03_<YYYYMMDD>.zip (UTC date; same-day re-runs replace it).
Members keep their path inside out/<project>/<id>/: unzipping the bundle there puts every file back in place.

method blender (blender-method.md §3): the zip also holds the shot's Blender renders, renders3d/s03[_v<NN>]/,
s03_preview[_v<NN>]/ and s03_keys[_v<NN>]/: the top-level files of each folder (beauty.mp4, the clip the compositor
uses; render.json; keys: first.png, last.png, keyframes.json). The PNG frame folders (beauty/, depth/, normal/, line/,
mask/: ~3 MB a 1080p frame, hundreds of MB a shot) stay out: the compositor uses beauty.mp4, and the frames are
rendered again from shots3d/s03.json. A folder without beauty.mp4 (render --no-mp4) brings its beauty/ frames, its
only picture; --with-frames brings every frame folder. --with-turntables adds renders3d/turntable-<asset>[_v<NN>]/
and the motion tests renders3d/motion-<asset>[_v<NN>]/ (the G2 model review; put it in the bundle of the G2 sample shot).
Without --episode-dir the episode text folder is looked up in the project working copy
projects/<project>/<ep<NN>|q<NN>-t<NN>>-*/ (git-ignored, pulled from Drive), then in the legacy series/<project>/.
The zip goes to Drive ClaudeFilmLab/<ProjectName>/04_SanXuat/<episode folder>/<YYYY-MM-DD>/ (docs/CONVENTIONS.md §11).
Prints the path, size and the Drive connector file reference `sha256:<hex>:<absolute path>`.

  python3 tools/bundle.py out/<project> --asset <slug> [--assets-md projects/<project>/<episode folder>/ASSETS.md] [--with-wip]

--asset: an approved 3D model as one zip (issue #85). The row of <slug> in ASSETS.md (projects/<project>/*/ASSETS.md or
projects/<project>/ASSETS.md; several rows: name the file with --assets-md) must have a DUYỆT that is not struck through
(`~~DUYỆT ...~~ RÚT LẠI` is withdrawn: exit 2). The approved files are the backtick names with a file extension from that
DUYỆT to the next ` · ` (a bare name sits next to the first full path: `huy_v3_1_lod.blend` beside
`out/<p>/characters/huy/huy_v3_1.blend`; `file.blend#Collection` counts as file.blend). Added: the top-level files of
out/<project>/*/renders3d/turntable-<slug>[_...]/ and motion-<slug>[_...]/ (stills, mp4, render.json; no frame folders),
projects/<project>/characters|locations/<slug>/NOTES.md, and with --with-wip the asset's wip/ folder. Written with
tools/packs.py to out/<project>/_packs/asset-<slug>_<version>.zip (version from the DUYỆT text, v3.1 -> v3-1, else its
date; members keep their path from the repo root; _pack.json manifest), Drive folder 02_KinhThu/NhanVat/<slug> (or
BoiCanh/<slug> for a location). drive_sync.py plan lists the zip as one upload and its files no longer one by one.
Exit 2: no row, no approval, approved files missing.
"""
import argparse, csv, datetime, glob, hashlib, io, json, os, re, shutil, sys, zipfile

LAB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(LAB, "tools"))
import episode_id  # noqa: E402
from textio import utf8_stdio  # noqa: E402  (cp1252 consoles, #103)
STORED = {".png", ".jpg", ".jpeg", ".mp4", ".webp", ".zip"}   # already compressed


EPISODE_ROOTS = ("projects", "series")   # project working copy first; series/ is the pre-Drive layout


def find_series_dir(media):
    """Episode text folder for out/<project>/<id>: projects/<project>/<ep<NN>|q<NN>-t<NN>>-*/ (or legacy series/...)."""
    ep = os.path.basename(os.path.normpath(media))
    project = os.path.basename(os.path.dirname(os.path.abspath(media)))
    if episode_id.parse_id(ep) is None:
        return None
    hits = []
    for root in EPISODE_ROOTS:
        hits = sorted(d for d in glob.glob(os.path.join(LAB, root, project, episode_id.dir_prefix(ep) + "-*"))
                      if os.path.isdir(d) and (episode_id.parse_dir(os.path.basename(d)) or ("",))[0] == ep)
        if hits:
            break
    if len(hits) > 1:
        print(f"warning: several episode folders match, using {hits[0]}", file=sys.stderr)
    return hits[0] if hits else None


def shot_media(media, shot):
    tag = f"_{shot}_"
    found = []
    for sub in ("plates", "clips"):
        root_dir = os.path.join(media, sub)
        for root, _dirs, names in os.walk(root_dir):
            for n in sorted(names):
                if tag in n:
                    full = os.path.join(root, n)
                    found.append((full, os.path.relpath(full, media)))
    return sorted(found, key=lambda x: x[1])


RENDER3D = "renders3d"
RENDER3D_FRAME_DIR = "beauty"      # the picture: kept when a render folder has no beauty.mp4


def render3d_dirs(media, shot, turntables=False):
    """Names of the renders3d/ folders of `shot` (s03, s03_v02, s03_preview, s03_keys...) and, with turntables, the
    turntable-<asset>[_v<NN>] folders (episode_id.RE_RENDER3D_DIR, the names check_episode.py accepts)."""
    try:
        names = sorted(os.listdir(os.path.join(media, RENDER3D)))
    except OSError:
        return []
    out = []
    for n in names:
        m = episode_id.RE_RENDER3D_DIR.match(n)
        if not m or not os.path.isdir(os.path.join(media, RENDER3D, n)):
            continue
        if m.group(1) == shot or (turntables and m.group(1) is None):
            out.append(n)
    return out


def render3d_media(media, shot, turntables=False, frames=False):
    """[(full path, path in the zip)] of the Blender renders of `shot` (see the module text): top-level files of each
    folder; sub-folders only with frames=True, except beauty/ of a folder that has no beauty.mp4. Hidden entries
    (.work/ of an interrupted keyframes run) are skipped."""
    found = []
    for n in render3d_dirs(media, shot, turntables):
        top = os.path.join(media, RENDER3D, n)
        has_mp4 = os.path.isfile(os.path.join(top, "beauty.mp4"))
        for root, dirs, names in os.walk(top):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            if root == top and not frames:
                dirs[:] = [d for d in dirs if d == RENDER3D_FRAME_DIR and not has_mp4]
            for fn in sorted(names):
                if not fn.startswith("."):
                    full = os.path.join(root, fn)
                    found.append((full, os.path.relpath(full, media)))
    return found


def prompts_rows(series_dir, shot):
    path = os.path.join(series_dir, "prompts.csv") if series_dir else None
    if not path or not os.path.isfile(path):
        return None
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    if not rows:
        return None
    header = rows[0]
    if "shot" not in header:
        print(f"warning: {path} has no 'shot' column; prompts not bundled", file=sys.stderr)
        return None
    i = header.index("shot")
    keep = [r for r in rows[1:] if len(r) > i and r[i].strip() == shot]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")   # RFC 4180
    w.writerow(header)
    w.writerows(keep)
    return buf.getvalue(), len(keep)


def anchors_for(series_dir, shot):
    path = os.path.join(series_dir, "anchors.json") if series_dir else None
    if not path or not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    sub = {k: v for k, v in data.items() if f"_{shot}_" in k}
    return json.dumps(sub, ensure_ascii=False, indent=2, sort_keys=True) + "\n", len(sub)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


FILM_TEXT_EXT = {".html", ".md", ".json", ".js", ".mjs", ".txt", ".csv", ".yaml", ".yml"}
FILM_SKIP_DIRS = {"node_modules", "renders", "frames", "cache", ".cache", "stills"}


def film_text_files(media):
    """Text sources of the cinecode film folder(s) under <media>/film (film.html, STATE.md, review/*.md, audio/mix.json...).

    Media and render output are skipped: they are large and rebuilt from these sources."""
    root = os.path.join(media, "film")
    out = []
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if d not in FILM_SKIP_DIRS and not d.startswith("."))
        for fn in sorted(fns):
            if os.path.splitext(fn)[1].lower() in FILM_TEXT_EXT:
                full = os.path.join(dp, fn)
                out.append((full, os.path.join("film", os.path.relpath(full, root))))
    return out


def add_member(z, arc, compress_type, src=None, data=None):
    """Write one zip member with fixed metadata (1980-01-01, mode 0644), from file `src` or text/bytes `data`.

    No mtime, no file mode, no clock: the same inputs give the same zip bytes, so an unchanged re-run keeps its
    sha256 and drive_sync.py does not plan the bundle for upload again."""
    info = zipfile.ZipInfo(arc.replace(os.sep, "/"), date_time=(1980, 1, 1, 0, 0, 0))
    info.external_attr = 0o644 << 16
    info.compress_type = compress_type
    if src is None:
        payload = data.encode("utf-8") if isinstance(data, str) else data
        with z.open(info, "w") as dst:
            dst.write(payload)
        return
    with open(src, "rb") as f, z.open(info, "w", force_zip64=os.path.getsize(src) >= 1 << 31) as dst:
        shutil.copyfileobj(f, dst, 1 << 20)


def bundle(media, shot, series_dir=None, today=None, with_film=False, with_turntables=False, with_frames=False):
    if not episode_id.RE_SHOT.match(shot):
        raise SystemExit(f"--shot must be s<NN> or s<NNN> (got {shot!r})")
    if not os.path.isdir(media):
        raise SystemExit(f"{media}: media folder not found")
    ep = os.path.basename(os.path.normpath(media))
    if episode_id.parse_id(ep) is None:
        raise SystemExit(f"{media}: expected out/<project>/ep<NN> or out/<project>/q<NN>t<NN>")
    series_dir = series_dir or find_series_dir(media)
    files = sorted(shot_media(media, shot) + render3d_media(media, shot, with_turntables, with_frames),
                   key=lambda x: x[1])
    if not files:
        raise SystemExit(f"no files containing _{shot}_ under {media}/plates or {media}/clips, "
                         f"and no Blender render {media}/{RENDER3D}/{shot}[_v<NN>|_preview|_keys]/")
    day = (today or datetime.datetime.now(datetime.timezone.utc).date()).strftime("%Y%m%d")
    out = os.path.join(os.path.abspath(media), "bundles", f"{ep}_{shot}_{day}.zip")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = out + ".part"
    notes = []
    r3 = sorted({arc.replace(os.sep, "/").split("/")[1] for _full, arc in files
                 if arc.replace(os.sep, "/").startswith(RENDER3D + "/")})
    if r3:
        notes.append(f"Blender renders {', '.join(r3)}" + (" with PNG frames" if with_frames else ""))
    with zipfile.ZipFile(tmp, "w") as z:
        for full, arc in files:
            comp = zipfile.ZIP_STORED if os.path.splitext(full)[1].lower() in STORED else zipfile.ZIP_DEFLATED
            add_member(z, arc, comp, src=full)
        pr = prompts_rows(series_dir, shot)
        if pr:
            add_member(z, "prompts.csv", zipfile.ZIP_DEFLATED, data=pr[0])
            notes.append(f"prompts.csv ({pr[1]} row(s))")
        if with_film:
            ft = film_text_files(media)
            for full, arc in ft:
                add_member(z, arc, zipfile.ZIP_DEFLATED, src=full)
            notes.append(f"film sources ({len(ft)} text file(s))")
        an = anchors_for(series_dir, shot)
        if an:
            add_member(z, "anchors.json", zipfile.ZIP_DEFLATED, data=an[0])
            notes.append(f"anchors.json ({an[1]} file(s))")
    os.replace(tmp, out)
    return out, files, notes, series_dir


# --- approved asset pack (--asset, #85) --------------------------------------------------------------------------

class AssetError(Exception):
    """Refused (exit 2): no ASSETS.md row, no approval line, approved files missing..."""


RE_STRIKE = re.compile(r"~~.*?~~", re.S)
RE_TICK = re.compile(r"`([^`]+)`")
RE_FILE_EXT = re.compile(r"\.[A-Za-z0-9]{1,6}$")
RE_VER = re.compile(r"\bv(\d+(?:[._]\d+)*)\b")
RE_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
APPROVED = "DUYỆT"


def assets_md_files(lab, project, given=None):
    if given:
        if not os.path.isfile(given):
            raise AssetError(f"--assets-md {given}: file not found")
        return [given]
    base = os.path.join(lab, "projects", project)
    return sorted(glob.glob(os.path.join(glob.escape(base), "*", "ASSETS.md"))) + \
        ([os.path.join(base, "ASSETS.md")] if os.path.isfile(os.path.join(base, "ASSETS.md")) else [])


def asset_row(files, slug):
    """(ASSETS.md path, row cells) of the row whose first cell is the slug; AssetError when none or several."""
    hits = []
    for path in files:
        with open(path, encoding="utf-8-sig") as f:
            for n, line in enumerate(f, 1):
                if not line.lstrip().startswith("|"):
                    continue
                cells = [c.strip() for c in line.strip().strip("|").split("|")]
                if cells and cells[0].strip("`* ") == slug:
                    hits.append((path, n, cells))
    if not hits:
        raise AssetError(f"{slug}: no row in {', '.join(files) or 'any projects/<project>/*/ASSETS.md'}")
    if len(hits) > 1:
        raise AssetError(f"{slug}: several rows ({', '.join(f'{p}:{n}' for p, n, _ in hits)}): name the file with "
                         "--assets-md")
    return hits[0][0], hits[0][2]


def approved_files(cells, slug):
    """(version label, [file tokens]) of the approval of an ASSETS.md row: the first DUYỆT not struck through
    (~~DUYỆT ...~~ RÚT LẠI = withdrawn), the backtick tokens with a file extension from there to the next ' · ' or the
    end of the cell. Bare names are resolved later against the folder of the first full path."""
    for cell in cells[1:]:
        text = RE_STRIKE.sub("", cell)
        i = text.find(APPROVED)
        if i < 0:
            continue
        seg = text[i:]
        cut = seg.find(" · ")
        seg = seg[:cut] if cut >= 0 else seg
        head = seg.split("`", 1)[0]
        ver = RE_VER.search(head)
        day = RE_DAY.search(head)
        label = ("v" + re.sub(r"[._]", "-", ver.group(1))) if ver else (day.group(0) if day else "approved")
        toks = []
        for t in RE_TICK.findall(seg):
            t = t.split("#", 1)[0].strip()
            if RE_FILE_EXT.search(t) and " " not in t:
                toks.append(t)
        if not toks:
            raise AssetError(f"{slug}: the {APPROVED} line names no file in backticks")
        return label, toks
    raise AssetError(f"{slug}: no approval line in ASSETS.md (a {APPROVED} that is not struck through)")


def resolve_files(lab, toks):
    full = [t for t in toks if "/" in t]
    base = os.path.dirname(full[0]) if full else None
    out = []
    for t in toks:
        rel = t if "/" in t else (f"{base}/{t}" if base else t)
        out.append((t, os.path.normpath(os.path.join(lab, rel))))
    return out


def asset_render_dirs(out_project, slug):
    """renders3d/turntable-<slug>[_...]/ and renders3d/motion-<slug>[_...]/ folders of every media folder (the G2 model
    review and the motion tests)."""
    pat = re.compile(rf"^(?:turntable|motion)-{re.escape(slug)}(?:_.*)?$")
    found = []
    for d in sorted(glob.glob(os.path.join(glob.escape(out_project), "*", RENDER3D, "*"))):
        if os.path.isdir(d) and pat.match(os.path.basename(d)):
            found.append(d)
    return found


def asset_bundle(out_project, slug, assets_md=None, with_wip=False):
    """Write out/<project>/_packs/asset-<slug>_<version>.zip (tools/packs.py, kind asset). -> (zip, manifest, notes)."""
    import packs as packmod
    out_project = os.path.abspath(out_project)
    project = os.path.basename(out_project)
    lab = os.path.dirname(os.path.dirname(out_project))
    if os.path.basename(os.path.dirname(out_project)) != "out" or not re.match(r"^[a-z0-9][a-z0-9-]*$", slug):
        raise AssetError(f"--asset needs out/<project> as the media folder and a slug (got {out_project}, {slug!r})")
    md, cells = asset_row(assets_md_files(lab, project, assets_md), slug)
    label, toks = approved_files(cells, slug)
    files = resolve_files(lab, toks)
    missing = [t for t, full in files if not os.path.isfile(full)]
    if missing:
        raise AssetError(f"{slug}: approved file(s) missing: {', '.join(missing)}")
    key = lambda full: os.path.relpath(full, lab).replace(os.sep, "/")
    outside = [t for t, full in files if not key(full).startswith((f"out/{project}/", f"projects/{project}/"))]
    if outside:
        raise AssetError(f"{slug}: approved file(s) outside out/{project}/ and projects/{project}/: {', '.join(outside)}")
    members = {key(full): full for _, full in files}
    notes = [f"{len(members)} approved file(s) ({label}, {os.path.relpath(md)})"]
    for d in asset_render_dirs(out_project, slug):
        tops = [os.path.join(d, n) for n in sorted(os.listdir(d))
                if os.path.isfile(os.path.join(d, n)) and not n.startswith(".")]
        members.update({key(f): f for f in tops})
        notes.append(f"{os.path.basename(d)}/ ({len(tops)} file(s))")
    kinds = {k.split("/")[2] for k in members if k.startswith(f"out/{project}/")} & {"characters", "locations"}
    kind = "locations" if kinds == {"locations"} else "characters"
    for k in ("characters", "locations"):
        note = os.path.join(lab, "projects", project, k, slug, "NOTES.md")
        if os.path.isfile(note):
            members[key(note)] = note
            notes.append(f"{k}/{slug}/NOTES.md")
            kind = k
    if with_wip:
        wip = os.path.join(out_project, kind, slug, "wip")
        n = 0
        for root, dirs, names in os.walk(wip):
            dirs[:] = sorted(x for x in dirs if not x.startswith("."))
            for nm in sorted(names):
                if not nm.startswith("."):
                    members[key(os.path.join(root, nm))] = os.path.join(root, nm)
                    n += 1
        notes.append(f"wip/ ({n} file(s))")
    drive = f"02_KinhThu/{'BoiCanh' if kind == 'locations' else 'NhanVat'}/{slug}"
    zpath = os.path.join(packmod.pack_dir(lab, project), f"asset-{slug}_{label}.zip")
    man = packmod.write_pack(zpath, [(k, full, k) for k, full in members.items()],
                             {"kind": "asset", "source": None, "asset": slug, "approved": label, "drive_folder": drive,
                              "assets_md": key(os.path.abspath(md)), "ignored": 0})
    return zpath, man, notes


def main(argv=None):
    utf8_stdio()
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__.split("\n\n", 1)[1])
    p.add_argument("media", help="out/<project>/<id> (ep<NN> or q<NN>t<NN>); with --asset: out/<project>")
    what = p.add_mutually_exclusive_group(required=True)
    what.add_argument("--shot", help="shot id, e.g. s03")
    what.add_argument("--asset", metavar="SLUG", help="approved model: pack the files of its DUYỆT line in ASSETS.md "
                                                      "+ turntable/motion renders + NOTES.md into out/<project>/_packs/")
    p.add_argument("--assets-md", default=None,
                   help="--asset: the ASSETS.md to read (default: projects/<project>/*/ASSETS.md and projects/<project>/ASSETS.md)")
    p.add_argument("--with-wip", action="store_true", help="--asset: also the wip/ folder of the asset")
    p.add_argument("--episode-dir", "--series-dir", dest="series_dir", default=None,
                   help="projects/<project>/<episode folder> (prompts.csv, anchors.json); default: looked up")
    p.add_argument("--with-film", action="store_true",
                   help="also include the cinecode film sources under <media>/film (html, md, json...; no media)")
    p.add_argument("--with-turntables", action="store_true",
                   help="method blender: also include renders3d/turntable-<asset>/ (the G2 model review)")
    p.add_argument("--with-frames", action="store_true",
                   help="method blender: also include the PNG frame folders of the renders (beauty/, depth/, normal/, "
                        "line/, mask/); large, normally rendered again instead")
    a = p.parse_args(argv)
    if a.asset:
        try:
            out, man, notes = asset_bundle(a.media, a.asset, a.assets_md, a.with_wip)
        except AssetError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        size = os.path.getsize(out)
        print(f"asset  {out}")
        print(f"files  {len(man['files'])}: " + ", ".join(notes))
        print(f"folder {man['drive_folder']} (drive_sync.py plan lists it as one upload)")
        print(f"size   {size} bytes ({size / 1e6:.2f} MB)")
        print(f"drive  sha256:{sha256(out)}:{out}")
        return 0
    out, files, notes, sdir = bundle(a.media, a.shot, a.series_dir, with_film=a.with_film,
                                     with_turntables=a.with_turntables, with_frames=a.with_frames)
    size = os.path.getsize(out)
    print(f"bundle {out}")
    print(f"files  {len(files)} media" + (", " + ", ".join(notes) if notes else "")
          + ("" if sdir else " (no episode dir found under projects/: prompts.csv/anchors.json not included)"))
    print(f"size   {size} bytes ({size / 1e6:.2f} MB)")
    print(f"drive  sha256:{sha256(out)}:{out}")


if __name__ == "__main__":
    main()
