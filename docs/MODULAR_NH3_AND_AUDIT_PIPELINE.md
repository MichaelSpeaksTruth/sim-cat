# Modular NH3 Kinetic Schema, Coupled Bed Physics & Supervised Audit Pipeline

This document describes the four modular engineering and auditing subsystems added to **Sim-Cat** for the **Ammonia ($\text{N}_2 + 3\text{H}_2 \rightleftharpoons 2\text{NH}_3$)** catalytic system while keeping the architecture extensible to future chemistries.

---

## 1. Centralized Chemical & Kinetic Parameter Schema

**Modules:**
- Python: [`nh3_system_config.py`](file:///c:/Superceed_vscode/classified/sim-cat/nh3_system_config.py), [`species_registry.py`](file:///c:/Superceed_vscode/classified/sim-cat/species_registry.py)
- TypeScript: [`src/lib/nh3SystemConfig.ts`](file:///c:/Superceed_vscode/classified/sim-cat/src/lib/nh3SystemConfig.ts), [`src/lib/nist/speciesRegistry.ts`](file:///c:/Superceed_vscode/classified/sim-cat/src/lib/nist/speciesRegistry.ts)

### Explicit Separation of Parameter Classes
1. **Rate Constants (`RateConstantSpec`):** Forward ($k_f$) and reverse ($k_r$) Arrhenius rate constants:
   $$k(T) = A \, T^\beta \exp\!\left(-\frac{E_a}{R T}\right)$$
   Tracks explicit `pre_exponential_units` and `activation_energy_units` (`J/mol`, `kJ/mol`, `cal/mol`).
2. **Adsorption Equilibrium Constants (`AdsorptionConstantSpec`):** Species-specific surface adsorption constants ($K_{\text{NH}_3}, K_{\text{N}_2}, K_{\text{H}_2}$) parameterized via van 't Hoff form:
   $$K_{\text{ads}, i}(T) = K_{0,i} \exp\!\left(-\frac{\Delta H_{\text{ads}, i}}{R T}\right)$$
   Tracks explicit pressure/concentration basis tags (`bar^-1`, `Pa^-1`, `atm^-1`, `m^3/mol`) and site exponents.
3. **Overall Reaction Equilibrium Constant (`EquilibriumConstantSpec`):** Evaluates $K_{\text{eq}}(T)$ from Shomate/JANAF $\Delta G^\circ(T)$ (`NIST_SHOMATE_GIBBS`) or Dyson empirical correlation (`DYSON_EMPIRICAL_KP`).

### Thermodynamic Consistency Guardrail & Injection Hooks
- `check_thermodynamic_consistency` / `checkThermodynamicConsistency` validates $(k_f(T)/k_r(T))^p$ against $K_{\text{eq}}(T)$ within a configurable tolerance (default `0.15`), emitting a structured `OK` / `WARNING` / `CRITICAL` report without interrupting solver execution.
- `ProprietaryKineticOverrides` allows domain engineers to inject proprietary kinetic, adsorption, or equilibrium parameters cleanly without modifying solver code.
- **Stoichiometric Mass Alignment:** $\text{NH}_3$ molar mass is standardized at `0.01703052 kg/mol` ($14.0067 + 3 \times 1.00794\text{ g/mol}$) so $2\,MW_{\text{NH}_3} - MW_{\text{N}_2} - 3\,MW_{\text{H}_2} = 0$ to machine precision.

---

## 2. Reactor Bed Physics: Catalyst Size Effect & Pressure Drop

**Modules:** [`src/lib/axialSolver.ts`](file:///c:/Superceed_vscode/classified/sim-cat/src/lib/axialSolver.ts), [`src/lib/eurokinEngine.ts`](file:///c:/Superceed_vscode/classified/sim-cat/src/lib/eurokinEngine.ts), [`axial_reactor_solver.py`](file:///c:/Superceed_vscode/classified/sim-cat/axial_reactor_solver.py), [`src/components/InputConsole.tsx`](file:///c:/Superceed_vscode/classified/sim-cat/src/components/InputConsole.tsx)

- **Catalyst Particle Size Effect ($d_p$):**
  - Supports characteristic particle diameter ($d_p$), pellet shape factor ($\psi \in [0.1, 1.0]$), internal porosity ($\epsilon_p$), tortuosity ($\tau$), mean pore diameter ($d_{\text{pore}}$), and `diffusivityMode` (`USER_SUPPLIED` or `BOSANQUET_AUTO` combining Knudsen + Fuller molecular diffusion via Bosanquet resistance summation).
  - Computes dynamic Thiele modulus ($\phi$) and effectiveness factor ($\eta$) along axial coordinate $z$, scaling $r_{\text{eff}} = \eta \cdot r_{\text{intrinsic}}$.
  - Asymptotic limit handling enforces $\eta \to 1.0$ cleanly as $d_p \to 0$ or $\phi \to 0$ without division-by-zero instability.
- **Ergun Axial Pressure Drop ($\Delta P$):**
  $$\frac{dP}{dz} = -\frac{G}{\rho_g d_p}\left(\frac{1 - \epsilon_b}{\epsilon_b^3}\right)\left[\frac{150(1 - \epsilon_b)\mu_g}{d_p} + 1.75 G\right]$$
  Dynamically updates mixture density $\rho_g(T, P, y_i)$, viscosity $\mu_g(T, y_i)$, and superficial mass flux $G$ at every integration step.
- **Toggle Flags:** `enablePoreDiffusion` / `enable_pore_diffusion` and `enablePressureDrop` / `enable_pressure_drop` allow direct ideal vs. non-ideal comparisons, alongside `reactionMode` (`reversible`, `synthesis`, `decomposition`).

---

## 3. Automated Random NIST Data Audit Pipeline

**Files:** [`scripts/nist_data_audit.py`](file:///c:/Superceed_vscode/classified/sim-cat/scripts/nist_data_audit.py), [`scripts/nist_reference_snapshot.json`](file:///c:/Superceed_vscode/classified/sim-cat/scripts/nist_reference_snapshot.json)

- Randomly samples $N$ species (prioritizing `NH3`, `N2`, `H2`) and $M$ temperature checkpoints across $[300, 1000]\ \text{K}$.
- Audits molecular weights ($MW$), $\Delta H^\circ_f(298.15)$, $S^\circ(298.15)$, Shomate $C_p(T)$, critical constants ($T_c, P_c, \omega$), Lennard-Jones ($\sigma, \varepsilon/k_B$), and Fuller diffusion volumes against the local NIST SRD 69 snapshot (with optional `--online` WebBook lookup and automatic offline fallback).
- Generates a console summary plus JSON and CSV discrepancy reports (`--out-dir scratch`):
  ```bash
  python scripts/nist_data_audit.py --num-species 6 --num-temps 4 --seed 42
  ```

---

## 4. Supervised Audit Excel (`.xlsx`) Export & UI Download

**Files:** [`excel_audit_export.py`](file:///c:/Superceed_vscode/classified/sim-cat/excel_audit_export.py), [`server.py`](file:///c:/Superceed_vscode/classified/sim-cat/server.py), [`src/lib/excelAuditDownload.ts`](file:///c:/Superceed_vscode/classified/sim-cat/src/lib/excelAuditDownload.ts), [`src/App.tsx`](file:///c:/Superceed_vscode/classified/sim-cat/src/App.tsx), [`src/components/ReportExportModal.tsx`](file:///c:/Superceed_vscode/classified/sim-cat/src/components/ReportExportModal.tsx)

Generates a lean, data-only, 100% formula-driven 2-tab `openpyxl` workbook (`SimCat_NH3_Audit_<YYYYMMDD_HHMM>.xlsx`) via `POST /api/audit/excel`:
1. **`Executive_Audit`** — single-page summary (max 8 columns wide, landscape fit-to-1-page) with 3 tight, data-only tables and zero legends or filler columns:
   - *Table 1 (Reactor & Catalyst Inputs):* `Parameter | Value | Units` (`T0`, `P0 [bar]`, `m_dot`, feed mole fractions, `Feed Mole Fraction Sum`, `L`, `Dt`, `A`, `G`, `eps_b`, `W_cat`, `dp`, `eps_p`, `tau_p`, `rho_cat`; toggle rows shown only if explicitly `OFF`).
   - *Table 2 (Species & NIST Constants):* Participating species only (`N2`, `H2`, `NH3`, plus `Ar` only if present) with `MW [g/mol]`, `Stoich nu_i`, `dHf_298 [kJ/mol]`, `S_298 [J/(mol*K)]`, and a live `SUMPRODUCT` `Stoichiometric Mass Check`.
   - *Table 3 (Kinetics, Equilibrium & Reactor KPIs):* Compact 2-row constants block (`A_f`, `Ea_f`, `A_r`, `Ea_r`, `R`, `D_eff`, `alpha`), live formulas at `Inlet`, `Mid-Bed`, and `Outlet` for `T`, `k_f`, `k_r`, `K_eq (Model)`, `(kf/kr)^0.5`, and `Diff [%]` vs NIST `K_eq`, plus Reactor Summary KPIs (`Outlet N2 Conversion [%]`, exact stoichiometric $\text{N}_2 + 3\text{H}_2 \rightleftharpoons 2\text{NH}_3$ `Equilibrium Conversion [%]` with live `Equilibrium Residual (Kp^2 - Qp^2)`, `Pressure Drop dP [bar]`, `Min Effectiveness eta [-]`, `Max Mass Balance Error [%]`).
2. **`Axial_Profile`** — 11 evenly spaced stations ($z/L = 0.0, 0.1, \dots, 1.0$) across 18 core columns (`z/L`, `T`, `P [bar]`, `dP [bar]`, `F_N2`, `F_H2`, `F_NH3`, `p_N2 [bar]`, `p_H2 [bar]`, `p_NH3 [bar]`, `k_f`, `k_r`, `r_intrinsic`, `Thiele phi`, `Effectiveness eta`, `r_effective`, `Conversion X [%]`, `Mass Balance Err [%]`, plus `D_eff` only if spatially varying), using clean textbook Excel formulas for `r_intrinsic`, `Thiele phi`, and `Effectiveness eta = (3/phi^2)*(phi/TANH(phi)-1)` without defensive `MAX`/`IF(AND(...))` clutter.

**Formatting:** Neutral dark headers, standard black text, subtle zebra striping, thin grid borders, frozen header panes, pressures in `bar`, conversions in `%`, and landscape 1-page print scaling (`fitToWidth=1, fitToHeight=1`).

---

## 5. Verification Commands

```bash
# Python backend & audit integrity suite (5 tests)
python -m unittest discover -s tests -v

# Automated NIST random data audit
python scripts/nist_data_audit.py --seed 42 --num-species 6 --num-temps 4

# Frontend type-check, production bundle, and Vitest suite (87 tests across 3 files)
npm run build
npm test
```
