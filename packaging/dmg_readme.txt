LyricVibe — READ ME FIRST
=========================

LyricVibe analyzes your audio files' lyrics and tags each track with
event-safe vibe labels (and writes an [LV:] block into the file).

This build is NOT Apple-notarized, so macOS blocks it on first launch
("LyricVibe is damaged and can't be opened"). The app is fine — do the
following ONCE and it opens normally after that.


INSTALL
  1. Drag LyricVibe.app to your Applications folder.
  2. Open Terminal:  Cmd+Space, type "Terminal", press Enter.
  3. Paste this line and press Enter:

        xattr -cr /Applications/LyricVibe.app

  4. Double-click LyricVibe in Applications. Done.


NO TERMINAL?  Double-click the app once (you'll see the blocked message),
then open  System Settings -> Privacy & Security  and click "Open Anyway".

GOT IT VIA AIRDROP OR USB?  You can usually skip the steps above and just
double-click.


REQUIREMENTS
  - Mac with Apple Silicon (M1 / M2 / M3 / M4).  (No Intel build yet.)
  - macOS 13 (Ventura) or newer.
  - Internet connection (classification runs on LyricVibe's cloud).


USING IT
  Drag audio files onto the window (or use the folder picker). The first
  track may take ~1-2 seconds while the cloud warms up; the rest are fast.


TROUBLE
  - "Damaged and can't be opened"  -> run the xattr command above.
  - No tags / "cloud unavailable"  -> check your internet connection.
  - Won't open on an Intel Mac     -> this build is Apple-Silicon only.
