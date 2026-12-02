# Legacy Heavenhold

The original lobby is selected after clearing stage 110010014 and before
opening stage 100190001. The server reads those gates from the installed
Global feature table. It returns a separate `UserHeavenHold` resource to the
legacy client's `/heavenhold/enter` request.

On the first visit, the local backend seeds the 72 original deployment spots,
then applies the installed starting layout. This restores the level-one inn,
Park, story portals, vendor, and obstacles at their original locations.
It writes the legacy response once, so reopening keeps both the placements
and their original clocks. The initial local visitor schedule uses up to four
eligible owned followers. Shop stock and assigned parties start empty. If an
import includes a captured legacy entry response, it serves as the initial state.

Signed tests exercise the earlier story gate, the switch to modern Heavenhold,
cache fields and reconnects. A temporary copy of the imported Global account
with its stage flags set to the earlier range verified all 72 placements and
the initial building, vendor, and portal IDs. This entry has yet to be verified
on an eligible Android session.

The legacy Guardian Base Camp uses its own portal clock and party collection.
Unlocking and editing a slot uses the installed Guardian Level and hero
requirements. Normal collection settles earned production from the previous
harvest time, up to 24 hours. Tickets use an owned inventory instance and
leave the normal collection clock intact. At the Guardian cap, excess points
convert to gold. Signed tests and a copied imported save exercised both
collection paths and verified that repeated requests do not pay twice.

Collect All uses the separate Soul Point and facility clocks. Inn production
depends on its level and the least developed of the three facility categories.
Gold buildings use the production rates and storage limits in their specs.
The hourly Inn ticket compares the client's per-slot preview with the server's
calculation before spending an owned ticket. It pays one hour per ticket and
preserves both ordinary harvest clocks. The Soul Point cap comes from the
saved asset balance and installed base capacity.

Collecting a visitor uses the average of the three facility scores and the
installed visitor multiplier. The super-visitor flag applies its separate
multiplier. The local scheduler uses the published visit interval and the
super-visitor probability. Collection retains the visitor list and updates
only the selected visitors' clocks.
