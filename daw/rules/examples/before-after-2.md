# Example: a FEATURE with scope control

## Scenario
The user asks to "add JWT authentication to the system".

## Without DAW (before)
The agent starts writing JWT code straight away, mixing auth + user management + roles into one
giant PR with no documented requirements.

## With DAW (after)
1. **CLASSIFY**: classifies it as FEATURE, assigns FEAT-005
2. **DEFINE**: writes a PRD with 12 acceptance criteria
   - **Scope control**: 12 ACs are over `split.criteria` and 4 modules over `split.modules`
   - The box that approves the PRD shows its split in 3 parts, and asks once for both:
     - FEAT-005a: basic login/logout
     - FEAT-005b: refresh tokens
     - FEAT-005c: RBAC
   - The user says yes: `daw split` writes the parts, FEAT-005 is paused, and work continues with
     FEAT-005a (4 ACs). Had they kept it whole, `daw split FEAT-005 --keep "<why>"` writes their reason
3. **PLAN**: threat modeling + a spec with 2 blocks
4. **CODE**: block 1 → test → block 2 → test → SAST
5. **VERIFY**: verify-module
6. **CLOSEOUT**: commit, PR, tracker updated

## Rules applied
- `.daw/rules/define.instructions.md` — the scope control gate
- The project's architecture conventions (`AGENTS.md`) — layer separation
- `.daw/rules/security.instructions.md` — threat modeling + SAST
- `.daw/rules/tracker.instructions.md` — the ticket in commits, and the tracker update
