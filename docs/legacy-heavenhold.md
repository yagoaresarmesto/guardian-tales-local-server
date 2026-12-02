# Legacy Heavenhold

The original lobby is selected after clearing stage 110010014 and before
opening stage 100190001. The server reads those gates from the installed
Global feature table. It returns a separate `UserHeavenHold` resource to the
legacy client's `/heavenhold/enter` request.

On the first visit, the local backend seeds the 72 original deployment spots,
the level-one inn at its native grid location, and the original sealed portals.
It writes the legacy response once, so reopening keeps both the placements
and their original clocks. The constructed initial state also has empty
visit, shop, and party records until those systems supply them. If an import
includes a captured legacy entry response, it serves as the initial state.

Signed tests exercise the earlier story gate, the switch to modern Heavenhold,
cache fields and reconnects. A temporary copy of the imported Global account
with its stage flags set to the earlier range verified all 72 placements and
the inn. This entry has yet to be verified on an eligible Android session.
