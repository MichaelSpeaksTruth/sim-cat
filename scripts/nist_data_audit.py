#!/usr/bin/env python3
"""
Automated Random NIST Data Audit Pipeline for Sim-Cat.

Randomly samples N species records (with prioritized coverage for NH3, N2, H2)
and M temperature checkpoints from the simulator's species database, and verifies:
  - Molecular Weights (MW in g/mol)
  - Standard Enthalpy of Formation (Delta_f H°_298)
  - Standard Entropy (S°_298)
  - Heat Capacity Cp(T) via Shomate polynomials across random temperature checkpoints
  - Critical constants (Tc, Pc, omega)
  - Lennard-Jones / transport parameters (sigma_LJ, eps/k_B, Fuller diffusion volume)

Compares internal database values against an authoritative local NIST reference
snapshot (and optional online NIST Chemistry WebBook lookup adapter with offline
fallback). Outputs a console summary plus machine-readable JSON & CSV reports.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import random
import re
import sys
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from species_registry import NIST_SPECIES_DB, SpeciesRecord, evaluate_shomate_cp

PRIORITY_SPECIES = ("NH3", "N2", "H2")
DEFAULT_SNAPSHOT_PATH = Path(__file__).resolve().parent / "nist_reference_snapshot.json"


@dataclass
class AuditTolerances:
    molecular_weight_rel_pct: float = 0.01  # ±0.01%
    thermochemical_rel_pct: float = 0.5     # ±0.5% (dHf, S°, Cp(T))
    critical_rel_pct: float = 0.5           # ±0.5% (Tc, Pc, omega)
    transport_rel_pct: float = 1.0          # ±1.0% (LJ sigma, eps/k, Fuller)
    zero_abs_tol: float = 1e-6              # For exact 0.0 reference states


@dataclass
class PropertyAuditResult:
    species_id: str
    property_name: str
    temperature_k: Optional[float]
    internal_value: float
    nist_reference_value: float
    unit: str
    abs_diff: float
    rel_error_pct: float
    tolerance_pct: float
    passed: bool
    source_tag: str


def _compute_rel_error_pct(internal: float, ref: float, zero_abs_tol: float) -> Tuple[float, float]:
    abs_diff = abs(internal - ref)
    if abs(ref) <= zero_abs_tol:
        if abs_diff <= zero_abs_tol:
            return abs_diff, 0.0
        return abs_diff, 100.0
    return abs_diff, (abs_diff / abs(ref)) * 100.0


def _shomate_cp_from_dict(s: Dict[str, float], T: float) -> float:
    T_clamped = min(max(T, s["t_min"]), s["t_max"])
    t = T_clamped / 1000.0
    return s["A"] + s["B"] * t + s["C"] * (t ** 2) + s["D"] * (t ** 3) + s["E"] / (t ** 2)


def fetch_nist_webbook_mw_online(cas_number: str, timeout_s: float = 4.0) -> Optional[float]:
    """
    Optional online NIST Chemistry WebBook lookup adapter.
    Returns molecular weight [g/mol] if reachable and parsed, else None (offline fallback).
    """
    try:
        import requests
    except ImportError:
        return None
    cas_clean = cas_number.replace("-", "")
    url = f"https://webbook.nist.gov/cgi/cbook.cgi?ID=C{cas_clean}&Units=SI"
    try:
        resp = requests.get(url, timeout=timeout_s)
        if resp.status_code != 200:
            return None
        m = re.search(r"Molecular weight</a>:\s*</strong>\s*([0-9]+(?:\.[0-9]+)?)", resp.text, re.IGNORECASE)
        if m:
            return float(m.group(1))
    except Exception:
        return None
    return None


def sample_species_and_temperatures(
    available_species: Sequence[str],
    n_species: int = 5,
    m_temps: int = 4,
    seed: Optional[int] = None,
    t_min: float = 300.0,
    t_max: float = 1000.0,
) -> Tuple[List[str], List[float]]:
    """
    Samples N species (prioritizing NH3, N2, H2 first, then random fill from remaining)
    and M randomized temperature checkpoints across [t_min, t_max].
    """
    rng = random.Random(seed)
    avail_set = list(dict.fromkeys(available_species))
    selected: List[str] = [sp for sp in PRIORITY_SPECIES if sp in avail_set]
    remaining = [sp for sp in avail_set if sp not in selected]
    rng.shuffle(remaining)

    target_n = min(max(n_species, 1), len(avail_set))
    if len(selected) > target_n:
        selected = selected[:target_n]
    else:
        selected.extend(remaining[: target_n - len(selected)])

    temps = sorted(round(rng.uniform(t_min, t_max), 2) for _ in range(max(m_temps, 1)))
    return selected, temps


def audit_species_database(
    species_db: Optional[Dict[str, SpeciesRecord]] = None,
    snapshot_path: Optional[Path] = None,
    n_species: int = 6,
    m_temps: int = 4,
    seed: Optional[int] = 42,
    tolerances: Optional[AuditTolerances] = None,
    try_online: bool = False,
) -> Dict[str, Any]:
    """
    Executes the full NIST data integrity audit against the local NIST reference snapshot
    (with optional online WebBook verification + transparent offline fallback).
    """
    db = species_db if species_db is not None else NIST_SPECIES_DB
    tol = tolerances or AuditTolerances()
    snap_file = snapshot_path or DEFAULT_SNAPSHOT_PATH

    with open(snap_file, "r", encoding="utf-8") as fh:
        snapshot = json.load(fh)
    ref_species = snapshot["species"]

    sampled_species, temp_checkpoints = sample_species_and_temperatures(
        list(db.keys()), n_species=n_species, m_temps=m_temps, seed=seed
    )

    checks: List[PropertyAuditResult] = []
    online_hits = 0

    for sp_id in sampled_species:
        rec = db[sp_id]
        ref = ref_species.get(sp_id)
        if not ref:
            continue

        mw_ref = ref["molar_mass_g_mol"]
        mw_source = "NIST Local Snapshot (SRD 69)"
        if try_online:
            online_mw = fetch_nist_webbook_mw_online(rec.cas_number)
            if online_mw is not None:
                mw_ref = online_mw
                mw_source = "NIST Chemistry WebBook (Online Verified)"
                online_hits += 1

        scalar_specs = [
            ("Molecular Weight (MW)", rec.molar_mass_g_mol, mw_ref, "g/mol", tol.molecular_weight_rel_pct, mw_source),
            ("Std Enthalpy of Formation (dHf_298)", rec.standard_enthalpy_formation_298_j_mol, ref["delta_hf_298_j_mol"], "J/mol", tol.thermochemical_rel_pct, "NIST-JANAF / CODATA Snapshot"),
            ("Std Entropy (S_298)", rec.standard_entropy_298_j_mol_k, ref["s_298_j_mol_k"], "J/(mol*K)", tol.thermochemical_rel_pct, "NIST-JANAF Snapshot"),
            ("Critical Temperature (Tc)", rec.critical_temperature_k, ref["critical_temperature_k"], "K", tol.critical_rel_pct, "NIST SRD 69 Snapshot"),
            ("Critical Pressure (Pc)", rec.critical_pressure_pa, ref["critical_pressure_pa"], "Pa", tol.critical_rel_pct, "NIST SRD 69 Snapshot"),
            ("Acentric Factor (omega)", rec.acentric_factor, ref["acentric_factor"], "[-]", tol.critical_rel_pct, "NIST / DIPPR Snapshot"),
            ("Lennard-Jones sigma", rec.lennard_jones_sigma_angstrom, ref["lennard_jones_sigma_angstrom"], "Angstrom", tol.transport_rel_pct, "Poling / Hirschfelder Snapshot"),
            ("Lennard-Jones eps/kB", rec.lennard_jones_epsilon_k, ref["lennard_jones_epsilon_k"], "K", tol.transport_rel_pct, "Poling / Hirschfelder Snapshot"),
            ("Fuller Diffusion Volume", rec.fuller_diffusion_volume, ref["fuller_diffusion_volume"], "[-]", tol.transport_rel_pct, "Fuller et al. (1966)"),
        ]

        for prop_name, internal_val, ref_val, unit, prop_tol, src_tag in scalar_specs:
            abs_d, rel_pct = _compute_rel_error_pct(internal_val, ref_val, tol.zero_abs_tol)
            checks.append(
                PropertyAuditResult(
                    species_id=sp_id,
                    property_name=prop_name,
                    temperature_k=None,
                    internal_value=internal_val,
                    nist_reference_value=ref_val,
                    unit=unit,
                    abs_diff=abs_d,
                    rel_error_pct=rel_pct,
                    tolerance_pct=prop_tol,
                    passed=(rel_pct <= prop_tol),
                    source_tag=src_tag,
                )
            )

        # Shomate Cp(T) verification at M randomized temperature checkpoints
        shomate_ref = ref["shomate_gas"]
        for T_chk in temp_checkpoints:
            T_eff = min(max(T_chk, shomate_ref["t_min"]), shomate_ref["t_max"])
            cp_int = evaluate_shomate_cp(rec, T_eff)
            cp_ref = _shomate_cp_from_dict(shomate_ref, T_eff)
            abs_d, rel_pct = _compute_rel_error_pct(cp_int, cp_ref, tol.zero_abs_tol)
            checks.append(
                PropertyAuditResult(
                    species_id=sp_id,
                    property_name="Heat Capacity Cp(T) [Shomate]",
                    temperature_k=T_eff,
                    internal_value=cp_int,
                    nist_reference_value=cp_ref,
                    unit="J/(mol*K)",
                    abs_diff=abs_d,
                    rel_error_pct=rel_pct,
                    tolerance_pct=tol.thermochemical_rel_pct,
                    passed=(rel_pct <= tol.thermochemical_rel_pct),
                    source_tag="NIST-JANAF Shomate Polynomial",
                )
            )

    passed_count = sum(1 for c in checks if c.passed)
    failed_checks = [asdict(c) for c in checks if not c.passed]

    return {
        "audit_timestamp": datetime.now(timezone.utc).isoformat(),
        "seed": seed,
        "sampled_species": sampled_species,
        "temperature_checkpoints_k": temp_checkpoints,
        "online_lookup_attempted": try_online,
        "online_hits": online_hits,
        "snapshot_source": str(snap_file),
        "tolerances": asdict(tol),
        "total_checks": len(checks),
        "passed_checks": passed_count,
        "failed_checks_count": len(failed_checks),
        "overall_passed": len(failed_checks) == 0,
        "failed_checks": failed_checks,
        "checks": [asdict(c) for c in checks],
    }


def write_audit_reports(report: Dict[str, Any], output_dir: Path, prefix: str = "nist_audit_report") -> Tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / f"{prefix}.json"
    csv_path = output_dir / f"{prefix}.csv"

    with open(json_path, "w", encoding="utf-8") as fj:
        json.dump(report, fj, indent=2)

    fieldnames = [
        "species_id",
        "property_name",
        "temperature_k",
        "internal_value",
        "nist_reference_value",
        "unit",
        "abs_diff",
        "rel_error_pct",
        "tolerance_pct",
        "passed",
        "source_tag",
    ]
    with open(csv_path, "w", newline="", encoding="utf-8") as fc:
        writer = csv.DictWriter(fc, fieldnames=fieldnames)
        writer.writeheader()
        for row in report["checks"]:
            writer.writerow(row)

    return json_path, csv_path


def print_console_summary(report: Dict[str, Any]) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print("=" * 92)
    print("SIM-CAT AUTOMATED NIST THERMOCHEMICAL & TRANSPORT DATA AUDIT")
    print("=" * 92)
    print(f"Timestamp:        {report['audit_timestamp']}")
    print(f"Sampled Species:  {', '.join(report['sampled_species'])} (seed={report['seed']})")
    print(f"Temp Checkpoints: {', '.join(f'{t:.1f} K' for t in report['temperature_checkpoints_k'])}")
    print(f"Overall Result:   {'PASS' if report['overall_passed'] else 'FAIL'} ({report['passed_checks']}/{report['total_checks']} checks passed)")
    print("-" * 92)
    for chk in report["checks"]:
        if chk["property_name"] == "Molecular Weight (MW)" or not chk["passed"]:
            status = "PASS" if chk["passed"] else "FAIL"
            t_str = f"@{chk['temperature_k']:.1f}K" if chk["temperature_k"] is not None else "298.15K/const"
            print(
                f"[{status:4}] {chk['species_id']:<4} | {chk['property_name']:<34} | {t_str:<13} | "
                f"DB={chk['internal_value']:>11.5g} vs Ref={chk['nist_reference_value']:>11.5g} {chk['unit']:<9} | "
                f"Err={chk['rel_error_pct']:.4f}% (tol {chk['tolerance_pct']}%)"
            )
    print("=" * 92)


def main() -> int:
    parser = argparse.ArgumentParser(description="Sim-Cat Automated Random NIST Data Audit Pipeline")
    parser.add_argument("--num-species", type=int, default=6, help="Number of species to sample (N)")
    parser.add_argument("--num-temps", type=int, default=4, help="Number of random temperature checkpoints (M)")
    parser.add_argument("--seed", type=int, default=None, help="Random seed (omit for random sampling each run)")
    parser.add_argument("--online", action="store_true", help="Attempt online NIST WebBook MW verification with offline fallback")
    parser.add_argument("--out-dir", type=str, default=str(ROOT_DIR / "scratch"), help="Output directory for JSON/CSV reports")
    args = parser.parse_args()

    report = audit_species_database(
        n_species=args.num_species,
        m_temps=args.num_temps,
        seed=args.seed,
        try_online=args.online,
    )
    print_console_summary(report)
    json_path, csv_path = write_audit_reports(report, Path(args.out_dir))
    print(f"JSON Report: {json_path}")
    print(f"CSV Report:  {csv_path}")
    return 0 if report["overall_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
