# C20 driver walk: condensing story members (failed: numbers re-rendered)

Same scratch install, db copy and config as `c13-walk.md`. `sw_nsa.py.txt` called `writer.condense`
on all 45 members of `nsa-story.json` through `prismis-condense` (claude-haiku-5-5, the real condense
service), with the earliest member's title as the story title. The extracts are in
`c20-extracts.json` and the output in `nsa-walk-output.txt`. All 45 condensed, none failed, at a cost
of $0.0705. No member is withheld: each carries an injection judgement with flagged false.

## The named statement is in the Chrome story, not the NSA story

The walk first ran on the NSA story, where no member holds the statement. The walk names "the member whose text says Google's post never says P-256 is broken". No member's
stored title or text holds such a statement. Every member was searched for a sentence with "never",
"not claim", "not say", "not state" or "not mention" that also names Google, Chrome, a blog or post,
P-256, a curve, ECDSA or ECC. There were no hits. The phrase comes from the exploration
(`docs/explorations/story-pipeline.md`, the condense paragraph), and the work order took it over
without checking that a member holds it. prismis-4e pointed to its home: the Chrome P-256 story ("Chrome plans to stop trusting P-256
certificate authorities on March 15", r/cybersecurity, Dec 4), which the exploration's composite
test quoted.

`sw_chrome.py.txt` condensed that story's four members (9e33fa08 r/cybersecurity, c322933e
Bleepingcomputer, 0dfad7cf Ars Technica, 84c48e7b r/cybersecurity) through the same condense
service, at a cost of $0.0071. The extracts are in `c20-chrome-extracts.json` and the output in
`chrome-walk-output.txt`. Member 9e33fa08's text reads: "It never says P-256 is broken, and its only
reference to the NSA is the CNSA 1.0 link." Its extract carries both halves:

- "The NSA has not said which algorithms the disclosed discoveries affect, and neither the NSA nor Google has confirmed Valsorda's reading. Google's post never says P-256 is broken." (the item's author)
- "Google's post gives no technical reason for the change, cites 'increased urgency', does not mention AI, and does not name the NSA; its only NSA link is to the CNSA 1.0 reference." (the item's author, reading Google's post)

That half of the walk passes. On the NSA story, these are the denials the members hold, and each one was kept:


- 83feaff6: "The warning does not establish that AES-256, Ed25519, X25519 or Tor's onion-service protocol has been broken; such claims require specific technical evidence."
- c6cc86fb: "Someone believed RSA 2048 had been broken based on rumor or conjecture, but that appears not to be the case." and "Cryptology's technical meaning of 'broken' does not mean cracked or decrypted."
- 456af4c0: "...the labs have not cracked encryption and no demonstration, encryption method or compute figure is given..." and "...neither the agency nor the labs confirmed it."
- fbd74485: "The affected algorithms remain unspecified; most believe this does not amount to a full RSA/ECDSA breakage."

## Numbers

Every digit run in each extract's claims was checked against that member's text, using title,
content, source name and URL, with commas removed. Six runs in three members are not literal there:

- 5a20f27d: "2^128" and "2^85", where the text reads "from 2128 to something around 285". The superscripts were flattened in the stored text, and the extract restores the exponent.
- 7aab41bf: "1990s", where the text reads "the ban on encryption we had in the 90s".
- 167f4811: "Vault 7", where the text reads "the Snowden and vault seven docs".

None is an invented number, but each is a re-rendering, and re-rendering is how a fact drifts. The
walk's "every number ... appears in that member's text" fails on these three members. The four
Chrome members' extracts carry no number that is missing from their text. The fix is to tighten the
condense prompt so numbers and names stay exactly as written ("90s", "vault seven", and a flattened
"2128" kept as written). It goes into the redesign that C13's failure starts.
