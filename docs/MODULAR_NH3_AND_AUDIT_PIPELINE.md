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

Generates a lean, 100% formula-driven 2-tab `openpyxl` workbook (`SimCat_NH3_Audit_<YYYYMMDD_HHMM>.xlsx`) via `POST /api/audit/excel`:
1. **`Executive_Audit`** — single-page summary (max 8 columns wide) with 4 compact tables:
   - *Table A:* Operating, geometry, catalyst inputs & physics toggles (`enable_eta`, `enable_dP`), plus live Excel formulas for mole-fraction sum, `MW_0`, `F_N2,0`, `A_bed`, and mass flux `G`.
   - *Table B:* Active participating species only (`N2`, `H2`, `NH3`, plus `Ar` only if present) with NIST audit status and live stoichiometric mass conservation formula (`SUMPRODUCT(MW, nu)`).
   - *Table C:* Kinetics & equilibrium constant verification at Inlet, Mid-Bed ($z/L=0.5$), and Outlet with live Excel formulas for $k_f, k_r, K_{\text{eq}}, (k_f/k_r)^{0.5}$, and thermodynamic `% diff`.
   - *Table D:* Key reactor audit KPIs (`X_N2,out`, `X_eq,out`, `Delta P` in bar, `Delta P / P_0`, `eta_min`, and `Max Mass Balance Err`) computed via live Excel formulas referencing `Axial_Profile`.
2. **`Axial_Profile`** — 11 evenly spaced stations ($z/L = 0.0, 0.1, \dots, 1.0$) across 20 columns with Blue ODE solver state inputs (`T`, `P [bar]`, `F_i`, `D_eff`) and Black live Excel formulas for `z`, `dP`, partial pressures `p_i [bar]`, `k_f`, `k_r`, `r_intrinsic`, `Thiele phi`, `Effectiveness eta`, `r_effective`, `Conversion X [%]`, and `Mass Balance Err [%]`.

**Formatting:** Frozen header panes, **Blue font (`#0000FF`)** for inputs/constants/solver states vs. **Black font (`#000000`)** for Excel formulas, pressures in `bar`, conversions in `%`, and auto-fitted column widths.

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
