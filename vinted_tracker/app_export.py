"""Export pour l'app Claude « Vinted Tracker » (app de bureau).

L'app lance `python -m vinted_tracker scan --json data/app_scan.json --thumbs data/thumbs
--progress-json` sur le PC, puis lit ce fichier. On y met :
- uniquement les annonces NON exclues (les exclusions ne doivent apparaître nulle part) ;
- les paramètres de frais nécessaires pour recalculer la marge dans l'app ;
- le chemin d'une miniature locale pour les annonces intéressantes : une app Claude
  ne peut pas charger d'image depuis internet, elle lit donc ces fichiers sur le disque.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from .config import Config

COLUMNS = [
    "id", "title", "search_name", "category", "brand", "size", "condition", "url", "price",
    "total_cost", "resale_price", "resale_net", "margin", "roi", "max_buy_price",
    "discount_vs_market", "ratio_to_median", "comps_median", "comps_n", "comps_level",
    "prix_neuf", "decote_neuf", "favourites", "fav_per_hour", "demand_ratio", "demand_level",
    "seller_login", "seller_rating", "seller_feedback_count", "status", "risk_score",
    "flags_text", "deal_score", "is_deal", "liquidity", "size_class",
]


def _download_thumbs(rows: pd.DataFrame, thumbs_dir: Path, progress) -> dict[str, str]:
    """Télécharge les photos (une par annonce) ; renvoie id -> nom de fichier."""
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    try:
        from curl_cffi import requests as cf
        session = cf.Session(impersonate="chrome")
    except Exception:
        return {}
    out: dict[str, str] = {}
    todo = [(str(r.id), r.photo_url) for r in rows.itertuples()
            if isinstance(r.photo_url, str) and r.photo_url.startswith("https://")]
    for k, (lid, url) in enumerate(todo):
        name = f"{lid}.jpg"
        path = thumbs_dir / name
        if path.exists() and path.stat().st_size > 0:
            out[lid] = name
            continue
        progress(f"Photos ({k + 1}/{len(todo)})", 0.98)
        try:
            r = session.get(url, timeout=15)
            if r.status_code == 200 and r.content and len(r.content) < 2_000_000:
                path.write_bytes(r.content)
                out[lid] = name
        except Exception:
            continue
    # ménage : on ne garde que les miniatures encore utiles
    keep = set(out.values())
    for f in thumbs_dir.glob("*.jpg"):
        if f.name not in keep:
            try:
                f.unlink()
            except OSError:
                pass
    return out


def export_for_app(df: pd.DataFrame, used: str, cfg: Config, json_path: Path,
                   thumbs_dir: Path | None, prev_ids: set[str], progress=lambda m, f: None,
                   max_thumbs: int = 120) -> dict:
    shown = df[df["status"] != "exclu"].copy()
    shown["id"] = shown["id"].astype(str)
    shown["is_new"] = ~shown["id"].isin(prev_ids) if prev_ids else False

    thumbs: dict[str, str] = {}
    if thumbs_dir is not None:
        interesting = shown[shown["is_deal"] | (shown["status"] == "à vérifier")]
        interesting = interesting.sort_values("deal_score", ascending=False).head(max_thumbs)
        thumbs = _download_thumbs(interesting, thumbs_dir, progress)
    shown["thumb"] = shown["id"].map(thumbs)

    cols = [c for c in COLUMNS if c in shown.columns] + ["is_new", "thumb"]
    records = json.loads(shown[cols].replace({np.inf: None, -np.inf: None}).to_json(orient="records"))

    payload = {
        "version": 1,
        "scan_id": str(df["scan_id"].iloc[0]) if "scan_id" in df and len(df) else "",
        "source": used,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "counts": {"analysed": int(len(df)), "shown": int(len(shown)),
                   "excluded": int((df["status"] == "exclu").sum()), "deals": int(shown["is_deal"].sum())},
        "settings": {
            "fees": cfg.fees, "resale": cfg.resale,
            "min_margin_eur": cfg.thresholds["min_margin_eur"], "min_roi": cfg.thresholds["min_roi"],
            "seller": cfg.raw.get("seller", {}),
        },
        "searches": [{"name": s.name, "category": s.category} for s in cfg.searches],
        "listings": records,
    }
    json_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = json_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, json_path)          # écriture atomique : l'app ne lit jamais un fichier à moitié écrit
    return payload["counts"]
