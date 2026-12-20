"""Curated, illustrative public-style sample datasets for the demo graph editor.

These datasets are synthetic but modeled on publicly known US drilling regions
(Permian Basin, Williston/Bakken, Eagle Ford) so visitors can try the editor
without uploading their own data. Well codes use a state-prefixed format that
matches the app's well-code pattern so chat/search works out of the box.

Nothing here is proprietary or tied to a specific operator's private records.
"""

from __future__ import annotations

from typing import Dict, List, Tuple

# --- USA public-style sample -------------------------------------------------

_USA_WELLS = (
    "wellcode,rig,contractor,area,location,wellType,xutm,yutm\n"
    "TX-101,PDS-517,Patterson-UTI,Permian Basin,Midland County TX,Horizontal,712345.0,3540210.0\n"
    "TX-102,HP-219,Helmerich & Payne,Permian Basin,Martin County TX,Horizontal,708900.0,3552300.0\n"
    "NM-201,NBR-88,Nabors,Permian Basin,Lea County NM,Horizontal,662100.0,3620450.0\n"
    "ND-301,PDS-442,Patterson-UTI,Williston Basin,McKenzie County ND,Horizontal,590300.0,5288700.0\n"
    "ND-302,TDW-15,True Drilling,Williston Basin,Williams County ND,Horizontal,585120.0,5310900.0\n"
    "TX-401,HP-306,Helmerich & Payne,Eagle Ford,Karnes County TX,Horizontal,678450.0,3182600.0\n"
)

_USA_REPORTS = (
    "wellcode,date,summary,fromPoint,toPoint,morningDepth,mudTypeName,mudMinWeight,mudMaxWeight,bitType\n"
    "TX-101,2024-03-04,Spud surface hole and drilled 17-1/2 inch section to 1500 ft; set conductor.,0,1500,1500,Spud Mud,8.6,8.9,Tricone\n"
    "TX-101,2024-03-06,Drilled 12-1/4 inch intermediate section to 6800 ft; mud weight raised for pressure control.,1500,6800,6800,WBM,9.4,9.8,PDC\n"
    "TX-101,2024-03-09,Kicked off curve and landed lateral in Wolfcamp A; steady ROP with PDC bit.,6800,9200,9200,OBM,10.6,11.0,PDC\n"
    "TX-102,2024-04-11,Drilled surface section to 1600 ft and ran surface casing; cemented to surface.,0,1600,1600,Spud Mud,8.6,9.0,Tricone\n"
    "TX-102,2024-04-14,Drilled intermediate to 7200 ft; minor losses in Spraberry controlled with LCM.,1600,7200,7200,WBM,9.6,10.1,PDC\n"
    "NM-201,2024-02-19,Surface hole drilled to 1450 ft; no NPT; ran and cemented 13-3/8 inch casing.,0,1450,1450,Spud Mud,8.7,9.0,Tricone\n"
    "NM-201,2024-02-23,Drilled 8-3/4 inch lateral in Bone Spring; sliding and rotating to hold inclination.,1450,10200,10200,OBM,10.8,11.3,PDC\n"
    "ND-301,2024-05-02,Spud and drilled surface to 2000 ft; set 9-5/8 inch surface casing in Bakken prospect.,0,2000,2000,Spud Mud,8.8,9.1,Tricone\n"
    "ND-301,2024-05-06,Drilled intermediate to 10500 ft; oil-based mud in place ahead of landing point.,2000,10500,10500,OBM,10.9,11.4,PDC\n"
    "ND-301,2024-05-10,Landed lateral in Middle Bakken; drilled 9800 ft lateral with good ROP.,10500,20300,20300,OBM,11.2,11.6,PDC\n"
    "ND-302,2024-06-15,Drilled surface hole to 1950 ft; ran surface casing and cemented to surface.,0,1950,1950,Spud Mud,8.7,9.1,Tricone\n"
    "ND-302,2024-06-19,Drilled curve and landed in Three Forks; minor stuck pipe freed with jarring.,1950,11200,11200,OBM,11.0,11.5,PDC\n"
    "TX-401,2024-01-22,Spud surface and drilled to 1400 ft; ran 10-3/4 inch casing in Eagle Ford prospect.,0,1400,1400,Spud Mud,8.6,8.9,Tricone\n"
    "TX-401,2024-01-26,Drilled lateral in Lower Eagle Ford; consistent gas shows while drilling.,1400,9600,9600,OBM,10.4,10.9,PDC\n"
)

_USA_MUD = (
    "wellcode,date,mudTypeName,minWeight,maxWeight,viscosity\n"
    "TX-101,2024-03-09,OBM,10.6,11.0,52\n"
    "NM-201,2024-02-23,OBM,10.8,11.3,55\n"
    "ND-301,2024-05-10,OBM,11.2,11.6,58\n"
)

_USA_BITS = (
    "wellcode,date,BitTypeCode,bitName,bitType,BitSizeCode,fromPoint,toPoint\n"
    "TX-101,2024-03-09,PDC-M516,Smith MDi516,PDC,8.75,6800,9200\n"
    "NM-201,2024-02-23,PDC-S616,Ulterra U616,PDC,8.75,1450,10200\n"
    "ND-301,2024-05-10,PDC-B713,Baker Hughes 713,PDC,8.75,10500,20300\n"
)

_USA_BITTYPES = (
    "code,bitName,description,bitType\n"
    "PDC-M516,Smith MDi516,5-blade 16mm PDC cutter,PDC\n"
    "PDC-S616,Ulterra U616,6-blade 16mm PDC cutter,PDC\n"
    "PDC-B713,Baker Hughes 713,7-blade 13mm PDC cutter,PDC\n"
)

_USA_FORMATIONS = (
    "recordId,formationName,lithology,depthPoint,wellcode,date\n"
    "F-TX101-1,Spraberry,Shale/Sandstone,4200,TX-101,2024-03-06\n"
    "F-TX101-2,Wolfcamp A,Shale,8100,TX-101,2024-03-09\n"
    "F-NM201-1,Bone Spring,Carbonate,9100,NM-201,2024-02-23\n"
    "F-ND301-1,Bakken,Shale,10400,ND-301,2024-05-06\n"
    "F-ND301-2,Three Forks,Dolomite,10900,ND-301,2024-05-10\n"
    "F-TX401-1,Eagle Ford,Shale/Marl,8200,TX-401,2024-01-26\n"
)


SAMPLE_DATASETS: Dict[str, dict] = {
    "usa": {
        "title": "USA shale wells (sample)",
        "description": (
            "6 illustrative horizontal wells across the Permian Basin, Williston/Bakken, "
            "and Eagle Ford, with daily reports, mud, bits, bit types, and formations. "
            "Synthetic data modeled on public US drilling regions."
        ),
        "wellCount": 6,
        # Ingest order matters: wells first, then reports, then facts/formations.
        "files": [
            ("wells", _USA_WELLS),
            ("reports", _USA_REPORTS),
            ("mud", _USA_MUD),
            ("bits", _USA_BITS),
            ("bittypes", _USA_BITTYPES),
            ("formations", _USA_FORMATIONS),
        ],
    },
}


def list_samples() -> List[dict]:
    """Metadata for available sample datasets (no file bodies)."""
    return [
        {
            "id": key,
            "title": ds["title"],
            "description": ds["description"],
            "wellCount": ds.get("wellCount"),
            "types": [kind for kind, _ in ds["files"]],
        }
        for key, ds in SAMPLE_DATASETS.items()
    ]


def get_sample_files(name: str) -> List[Tuple[str, str]]:
    """Return [(kind, csv_text), ...] for a named sample, or raise KeyError."""
    ds = SAMPLE_DATASETS.get(name)
    if not ds:
        raise KeyError(f"Unknown sample dataset: {name!r}")
    return list(ds["files"])
