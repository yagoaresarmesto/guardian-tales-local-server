# Hero equipment repair at login

After loading the account, Guardian Tales 3.57 checks each hero’s equipment against its inventory of owned item instances. When a numeric reference cannot be found, the client marks that hero for repair. It sends one signed request to `/user/fix-character-equipments` with the account’s hero instance IDs in `characterIds`.

The local server checks Weapon 1, Weapon 2, Accessory 1, Costume, both cards (`Orb1` and `Orb2`), Merch, Relic, and each individual weapon-costume entry. It clears an unresolved numeric slot and removes an unresolved weapon costume from its map. Null slots, embedded item objects and known inventory instances retain their values. A shared item reference or an unusual equipment type alone does not trigger the native repair flag.

The response contains the current user ID, revision and roster. A successful repair increments the revision once for the whole batch. A repeated request returns the current roster, including any subsequent equipment edits. The login coroutine waits for the response and continues through normal account-resource processing.

Verification used signed local requests and an in-memory copy of the imported save. All 171 heroes and 138 weapon-costume references passed the check as saved. Introducing a missing weapon and a missing weapon costume on that copy repaired both with one revision increment.
