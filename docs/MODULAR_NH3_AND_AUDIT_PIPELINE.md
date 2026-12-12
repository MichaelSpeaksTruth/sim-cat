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

Generates a 5-sheet, formula-driven `openpyxl` workbook (`SimCat_NH3_Audit_<YYYYMMDD_HHMM>.xlsx`) via `POST /api/audit/excel`:
1. **`01_Audit_Summary_&_Metadata`** — metadata, physics toggles, thermodynamic consistency status, and live Excel mass/N-atom balance closure formulas.
2. **`02_Species_&_NIST_Audit`** — $MW$, $\nu_i$, critical/LJ constants, Shomate coefficients, NIST audit pass/fail status, and stoichiometric mass check (`SUMPRODUCT`).
3. **`03_Inputs_&_Catalyst_Specs`** — all operating, feed, reactor, and pellet inputs with units and formula-derived area/mass-flux checks.
4. **`04_Kinetics_&_Equilibrium_Trace`** — raw Arrhenius / van 't Hoff parameters plus live Excel temperature-trace formulas for $k_f, k_r, K_{\text{ads},i}, K_{\text{eq}}$, and thermodynamic consistency `% diff`.
5. **`05_Axial_Solver_Profile`** — node-by-node axial state ($z, W, T, P, \Delta P, \rho_g, \mu_g, u, G, F_i, P_i, k_f, k_r, K_{\text{ads},i}, K_{\text{eq}}, r_{\text{int}}, \phi, \eta, r_{\text{eff}}, X, X_{\text{eq}}$) with live Excel formulas for total mass flow $\sum F_i \cdot MW_i$ and `% error` at every node.

**Formatting:** Frozen header panes, explicit **Units** rows, **Blue font** for inputs vs. **Black font** for Excel formulas, scientific/decimal number formatting, and generous auto-fitted column widths.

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
