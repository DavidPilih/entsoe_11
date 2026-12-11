"""Naredi Word dokumente iz shranjenih rezultatov primerjave, brez simulacije.

Uporaba (iz mape projekta):
    py porocila/naredi_porocila.py                 -> zadnji shranjeni rezultat
    py porocila/naredi_porocila.py pot/do/datoteke.pkl
    py porocila/naredi_porocila.py --seznam        -> izpiše shranjene rezultate

Ročni vnosi (lokacija, tip opreme BHEE, ...) se vzamejo iz rezultata (kar je
bilo vpisano v appu), lahko pa jih prepišeš v porocila/vnosi.json, npr.:
    {"LOKACIJA": "Domžale", "TIP_OPREME_BHEE": "LFP kontejner"}
Dokumenti se shranijo v porocila/izhod/.
"""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from porocila import report_template as rt  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Word poročila iz shranjenega rezultata primerjave.")
    parser.add_argument("snapshot", nargs="?", help="pot do .pkl (privzeto zadnji v porocila/snapshoti)")
    parser.add_argument("--seznam", action="store_true", help="izpiši shranjene rezultate")
    args = parser.parse_args()

    if args.seznam:
        for path in sorted(rt.SNAPSHOT_DIR.glob("*.pkl"), key=lambda p: p.stat().st_mtime):
            print(path.name)
        return

    path = Path(args.snapshot) if args.snapshot else rt.latest_snapshot()
    if path is None or not path.exists():
        print("Ni shranjenega rezultata. V appu enkrat poženi »Primerjaj načine upravljanja«.")
        sys.exit(1)
    print(f"Rezultat: {path.name}")
    snapshot = rt.load_snapshot(path)

    overrides = dict(snapshot.get("overrides") or {})
    vnosi = HERE / "vnosi.json"
    if vnosi.exists():
        overrides.update(json.loads(vnosi.read_text(encoding="utf-8")))

    reports = rt.build_reports(snapshot, overrides=overrides)
    rt.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    customer = rt._safe_name((snapshot.get("metadata") or {}).get("customer"))
    for kind, (data, missing) in reports.items():
        out = rt.OUTPUT_DIR / f"{customer} - {rt.REPORT_TITLES.get(kind, kind)}.docx"
        try:
            out.write_bytes(data)
        except PermissionError:
            print(f"  {out.name}: datoteka je odprta v Wordu, zapri jo in poženi znova.")
            continue
        print(f"  {out.name}  ({len(missing)} rdečih polj)")
        if missing:
            print("     " + ", ".join(missing))
    print(f"Shranjeno v: {rt.OUTPUT_DIR}")


if __name__ == "__main__":
    main()
