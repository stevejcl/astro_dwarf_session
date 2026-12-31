# Astro Dwarf Session

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)


Astro Dwarf Session automates and monitors imaging sessions for Dwarf II, Dwarf 3, and Dwarf Mini telescopes. It runs as a lightweight local web app (built with [NiceGUI](https://nicegui.io)) that you open in a browser or as a native desktop window — and, since it's a web app, from your phone or tablet too, on the same network.

> 🌌 **This project is part of the [Dwarfium Lite Suite](https://stevejcl.github.io/Dwarfium-Lite-Suite/)** — Dwarfium Hub, Dwarfium Lite and Dwarfium Scope Archive. The complete documentation (get started, "I want to…" recipes, reference) is here: **[stevejcl.github.io/Dwarfium-Lite-Suite](https://stevejcl.github.io/Dwarfium-Lite-Suite/)**

> **Note:** this project used to ship a Tkinter desktop GUI (`astro_dwarf_session_UI.py`). That interface is retired — a full rewrite on NiceGUI now covers everything it did and more, including proper multi-device support. The old Tkinter code is preserved on the `V3-multi` branch for reference.

<img width="1010" height="579" alt="AstroDwarfUI_Home Screen" src="https://github.com/user-attachments/assets/6722400a-896e-45df-9579-eba1b5117333" />

<img width="1010" height="807" alt="AstroDwarfUI_Home Screen_Black" src="https://github.com/user-attachments/assets/db7010ae-0d98-4ebf-8098-1b0363aaa6fd" />

<img width="1011" height="905" alt="AstroDwarfUI_Home Screen_Live Capture" src="https://github.com/user-attachments/assets/fd6645fe-9585-493e-8399-49c64db74e1f" />

<img width="1010" height="1031" alt="AstroDwarfUI_Add_New_Site" src="https://github.com/user-attachments/assets/d48b3d92-6d3d-4d5e-9f52-d98629ddc38f" />

<img width="1011" height="530" alt="AstroDwarfUI_Add_Device" src="https://github.com/user-attachments/assets/d4a4dd81-bc96-423f-824c-df239a7e581f" />

<img width="1010" height="1080" alt="AstroDwarfUI_Device_Settings" src="https://github.com/user-attachments/assets/bdb5b303-9bd2-420b-8528-9b4feb48db94" />

<img width="1010" height="808" alt="AstroDwarfUI_Manual_Config" src="https://github.com/user-attachments/assets/44c287e9-8188-40dd-a16f-09186ab70c70" />

<img width="869" height="1116" alt="AstroDwarfUI_Device_Card" src="https://github.com/user-attachments/assets/ef433f59-3f2b-4e41-8ae0-107b77d123ef" />

<img width="868" height="1690" alt="AstroDwarfUI_Program_Editor" src="https://github.com/user-attachments/assets/92c88521-93c8-4871-ad7e-67c7e7867754" />

<img width="1010" height="1080" alt="AstroDwarfUI_DSO_Catalog" src="https://github.com/user-attachments/assets/9de187a1-b058-4fd0-bbb0-d90e2eeda88a" />

<img width="868" height="946" alt="AstroDwarfUI_Sky_Best_Slot" src="https://github.com/user-attachments/assets/4ea3857c-4550-4ae1-81db-b51d0c34b7b0" />

<img width="869" height="564" alt="AstroDwarfUI_Program_Scripts" src="https://github.com/user-attachments/assets/b960476f-de27-427a-84d5-6afaefc99b05" />

<img width="1012" height="980" alt="AstroDwarfUI_Program_Results" src="https://github.com/user-attachments/assets/9cef2a38-87cd-44b4-ab72-05506a6836cb" />

<img width="1012" height="1080" alt="AstroDwarfUI_Program_Native_Schedule" src="https://github.com/user-attachments/assets/a4da50a9-0402-4726-a920-cf3655087a05" />

<img width="1010" height="794" alt="Screen_Dwarf_Session_Explorer" src="https://github.com/user-attachments/assets/13fa5367-5671-43e5-ae4b-88154625fcf3" />

<img width="1012" height="793" alt="Screen_Dwarf_Session_Explorer_full" src="https://github.com/user-attachments/assets/2bc6ea28-57f8-459c-af9b-4ae623e95aa9" />

<img width="1056" height="2165" alt="AstroDwarfUI_Watch_Screen" src="https://github.com/user-attachments/assets/5f13b806-b800-4433-a535-17ab9c02fa93" />

<img width="1554" height="2357" alt="AstroDwarfUI_Milky_Way_Planner" src="https://github.com/user-attachments/assets/b978e0f9-eddf-4db5-80da-8fa7a4bb151b" />

<img width="780" height="580" alt="AstroDwarfUI_Session_Link_Archive" src="https://github.com/user-attachments/assets/5e98b60f-2ca5-422c-baa3-065b6ddf835f" />

<img width="1182" height="831" alt="Dwarfium_Scop_Archive_Auto_import_Session" src="https://github.com/user-attachments/assets/eac0cfb7-37df-42e9-aa9e-dff3ffac7166" />

## What it does

- **Connects to your Dwarf(s)** over Wi-Fi (BLE pairing built in, plus a no-Bluetooth manual config path for when a BLE adapter isn't cooperating — see below) and talks to them live over the same WebSocket/protobuf protocol the official app uses.
- **Controls several telescopes from one app**, side by side — a "mission control" dashboard shows every paired Dwarf at a glance: connected/disconnected, battery, sensor temperature, free storage, live capture progress (captured/requested count, stacked count, scheduled stop time if set), a live camera thumbnail while a capture is running, and the result of the last finished program. A **Connect all** button brings every disconnected Dwarf online in one click instead of opening each one's own page. Each card shows the target being shot (this app's program, the Dwarf's own shooting schedule, or any other capture), and can be reordered or hidden (a Dwarf not used for now keeps only its header and isn't auto-connected). Only one instance of the app on a PC drives a given Dwarf at a time; another one shows it as used elsewhere, with a link to the first one's watch page.
- **Sites** bundle a Wi-Fi network and a location (lat/long, timezone) under one name, reusable across every Dwarf that observes from there — pick one instead of retyping the same Wi-Fi password and coordinates for every device, every time you change location.
- **Maps your horizon** with the Dwarf itself (Dwarf 3 or Mini): a few minutes of automatic photos all round give the line of the trees and roofs, saved as a **spot** of the Site — then every planning tool only suggests what you can really see from there (see [Spots and horizon](#spots-and-horizon)).
- **Runs and schedules imaging programs**: build a program once (goto, calibration, EQ Solving, camera settings, capture — including Mosaic panels) and either run it live or schedule it for later. A background scheduler picks up due programs even with no browser tab open. A capture step can optionally be given a scheduled end time — if the requested image count isn't reached by then, the session is stopped cleanly instead of running indefinitely. All times are the Dwarf's **site** time (the timezone set on its Site), whatever the timezone of the PC running the app or of the browser — handy for remote setups (e.g. a mini PC on site reached over Tailscale).
- **Picks targets from Stellarium or from a built-in DSO catalog** shared with [Dwarfium Scope Archive](https://github.com/stevejcl/dwarfium-scope-archive) (~880 objects: Messier, NGC, IC, Caldwell, bright stars) — search by name, filter by type, sorted by how high each object gets in the dark tonight. Once a target is set, an **altitude chart** shows its height over the night together with the Sun (darkness) and the Moon (phase and distance), highlights the best slot (dark sky + above a minimum altitude you choose), and fills in the program's start/end time in one click — in both the program editor and the native shooting-schedule editor (where already-planned targets are shown on the chart).
- **Times eclipsing binaries' minima** for variable-star photometry: the next minima seen from the site, from the AAVSO's VSX elements, turned into a program covering the eclipse in one click — the raw FITS then measured in Siril or AstroImageJ (see [Variable stars](#variable-stars-eclipsing-binary-minima)).
- **Syncs and monitors the Dwarf's own on-device shooting schedule** (the native, firmware-side scheduling feature, separate from this app's own program scheduler) — view every schedule currently stored on the device with live status (planned/in progress/completed/expired) and per-target progress, delete one, or queue one for the next connection while offline.
- **Spreads a batch of targets across identical Dwarfs**: when two or more paired devices share the same model, sending a session from the target-catalog page can target "any available" one of that model instead of a specific device, and the app picks whichever is actually free at send time.
- **Plans a Milky Way mosaic** from a standalone planning tool (no login, works from a phone) — pick a Site or use your own location, see a twilight-aware sky chart with the galactic plane and a Moon position/phase check per tile, generate a grid of tiles sized to your Dwarf's own Wide field of view, and send the whole schedule straight into this app's scheduler.
- **Checks what the Dwarf actually saved**: a **View** / **Check** button on finished programs and native schedule tasks finds the session in the Dwarf's album and shows images stacked / taken, integration time and the stacked thumbnail; the counts are then kept and shown directly in the lists.
- **Archives a session with [Dwarfium Scope Archive](https://github.com/stevejcl/dwarfium-scope-archive)** in one click — it imports that session from the Dwarf and opens its Transfer page with it preselected (see below).
- **Lets you browse the sessions already on the device** — a dedicated explorer lists real astro sessions straight from the Dwarf's own storage, sorted newest first, with thumbnails and a one-click enlarged view showing target, date, exposure, gain, and IR filter, and the stacked image to download (JPG, or the Dwarf's own PNG).
- **Keeps a live step-by-step trace** of what a running program is doing, and a full log viewer for anything that needs a closer look.
- **Watch mode** (`/watch`) — a read-only dashboard and per-device view for spectators on the same network: live camera preview, battery/temperature, capture progress, exposure/gain/filter. No path in this mode can ever send a command to a device, by construction, so it's safe to hand someone the link without handing over control.
- **Installs to your phone's home screen** as a standalone app (no browser address bar) via built-in PWA support.
- **English and French**, and any other language added as a locale file (see [Adding a language](#adding-a-language)).

## Installation

### Prerequisites
- Python 3.12+
- Windows, macOS, or Linux

### Setup
```sh
git clone <this repo>
cd astro_dwarf_session

Install a virtual env
python -m venv myenv
Add Rights on Windows
Set-ExecutionPolicy -ExecutionPolicy Bypass -Scope Process
Activate the virtual env
myenv\Scripts\activate

Install the dependency
python -m pip install -r requirements.txt
python -m pip install -r requirements-local.txt --target .
```

Note: The dwarf_python_api library must be installed locally in the root path of this project using the --target . parameter.


### Running
```sh
python astro_dwarf_ui.py
```
This opens a native desktop window by default, backed by a local web server. To run it server-only (no desktop window, useful headless or to just use it from a browser/phone):
```sh
python astro_dwarf_ui.py --no_native
```
Then open `http://<this-computer's-IP>:<port>` from any device on the same network — the port is chosen automatically and printed on startup, or pass `--port` to fix it.

On a phone, open that same address in the browser, then use "Add to Home Screen" (iOS Safari) or "Install app" (Android Chrome) to get an app-like icon with no address bar.

**HTTPS for phones (app full screen).** Android installs the app as a real full-screen app only over HTTPS. On a Dwarf's **Settings** page (or the **+** page, before the first Dwarf), the last card **HTTPS for phones** turns on a second address in HTTPS on port 8443 (`https://<this-computer's-IP>:8443`, set with `ASTRO_DWARF_HTTPS_PORT`); plain HTTP and the PC's window stay as they are. Then:
1. On the phone, download the certificate authority from the card and install it, once (the card says where: on Android *Install a certificate → CA certificate*, on iPhone the downloaded profile then full trust in *Certificate Trust Settings*).
2. Open the HTTPS address in Chrome and choose *Install app*: it then opens full screen, without the address bar.

The certificate covers this PC's local addresses (LAN, Tailscale, localhost, `<name>.local`) and is renewed by itself when an address changes, so the phone is set up only once. The app's own certificate authority is limited to private networks; a phone that already trusts Dwarfium's can use it instead (its folder in the card), and then skips step 1. Files in `~/.astro_dwarf_session/https/` (`ASTRO_DWARF_CERT_DIR` to move them).

## Usage

### Sites
Before pairing or configuring a device, it helps to have at least one Site set up: `/sites` lets you name a Wi-Fi network + location (with a "use current location" button, browser-based) once and reuse it everywhere. Every place that needs a Wi-Fi/location pair — pairing a new device, the no-Bluetooth manual config wizard, a device's own settings page — has a Site picker with an inline "+" to create one on the spot, so you're never forced to leave the page you're on just to set up the first Site.

### Spots and horizon
A Site can hold several **spots** — the terrace, the back of the garden… — each with its own **horizon**: the height of the trees, roofs and hills all around. Once a spot is set, the app only counts a target as visible when it is above both your minimum altitude and that horizon, so it no longer suggests a target hidden behind the neighbour's tree.

**Creating a spot** (on `/sites`, *Spots and horizons* of the Site):
- **Capture the horizon with a Dwarf** (Dwarf 3 or Dwarf Mini, connected to the app), in daylight — preferably overcast — making sure the Sun cannot enter the lenses' field (the app asks you to confirm it): set the Dwarf level on its spot, in alt-az mode, and turn the whole support so that it faces due South (compass); the app then brings the camera to the horizontal and takes wide-angle photos all the way round by itself, with progress and a stop button. It assembles the panorama, finds the line of the trees and roofs, and shows it for checking — you can correct it by hand — then saves the spot. A complete capture saves its spot even if nobody is watching; the photos are also kept in `horizon_captures/`.
- **Import a horizon file (.hrz)** ("azimuth altitude" lines, as written by N.I.N.A.), or **Build from a capture (.zip)** of an earlier capture folder.
- **Export to Stellarium** downloads a spot as a Stellarium landscape, to see the same horizon there.

**Where the horizon is used:**
- **Altitude chart** (program editor and native schedule): the horizon is drawn under the target, the site's spots are ranked by the longest visible slot, and *Use best slot* takes the slot of the chosen spot.
- **Pick from catalog**: a *Visible* column gives how long each object is really visible tonight, and when — from one spot, or from the best of all the spots — with a *Visible at least* filter (1 to 6 h) and the list sorted by that time.
- **JD Catalog** (`/catalog`, button on the dashboard and the Programs page): when programming several targets, you pick the Dwarf then its spot; each target is placed only inside its visible window from that spot, and the targets can be shared automatically between several Dwarfs, one spot each.
- **Milky Way mosaic planner**: pick the spot after the Site; the sky chart draws its horizon and the tiles are only scheduled above it.

The spots used are those of the Sites within 2 km of the Dwarf's configured position. They are stored in `spots.json`, next to `sites.json`. Without spots, everything works as before.

### Pairing a device
From the dashboard, tap **+** to pair a new Dwarf over Bluetooth — pick a Site (for its Wi-Fi credentials and location) and it walks you through selecting the device and joining that network. Once paired, the device shows up on the dashboard permanently (until you remove it).

If a device's Wi-Fi was already configured through the official DwarfLab app (so it reconnects to that network on its own at startup) — or if Bluetooth pairing isn't an option on this machine (a common issue: `bleak` failing to detect the BLE adapter at all) — the dashboard's Wi-Fi icon opens a manual config wizard instead: pick a Site, the model, and enter the IP/UID shown in the DwarfLab app's own "My Device" screen. No Bluetooth involved.

### Live control
Open a paired device from the dashboard to reach its control page: camera settings (exposure, gain, binning, IR filter — per-model, since Dwarf II/3/Mini each have their own filter set), one-off actions (calibration, EQ Solving with a live Azimuth/Altitude correction readout, goto, reboot), the live camera stream (Tele and Wide each in their own collapsible panel — show both, one, or neither), and a "Force Bluetooth reconnect" recovery option for when the device's IP changed and the normal reconnect stopped working.

The camera previews have a **Stacked / Last frame** switch (the official app's own toggle, read back from the Dwarf when it connects). The light and power-indicator buttons, like this switch, also work while a program is capturing. EQ Solving's correction readout shows which way to turn the azimuth / altitude knobs, with the same convention on every model. A **Shut down** button, at the far right of Disconnect, powers the Dwarf off after a confirmation.

### Waking up a Dwarf from the phone
When a Dwarf no longer answers on the home Wi-Fi (even to the official app), switching it to its own hotspot over Bluetooth wakes it up; it then joins the home Wi-Fi again. If the PC is too far from the Dwarf for its Bluetooth, open `/wake-dwarf` on the phone, close to the Dwarf (Settings → "Wake up from the phone" has its QR code and link): **Wake up (hotspot)**, then if needed **Back to the home Wi-Fi** — the app then reconnects to the Dwarf by itself (up to 3 minutes, its new IP saved if it changed; not while a program runs on it) and the phone shows the result, with a link to the Dwarf's page in the app. Close the official app first (one Bluetooth connection at a time).
The page uses the phone browser's Bluetooth (Web Bluetooth), which needs a secure page: on Android, open `chrome://flags/#unsafely-treat-insecure-origin-as-secure` in Chrome, enable it, add the app's address (e.g. `http://192.168.1.10:8080`, shown on the page) and relaunch Chrome — once per phone. With **HTTPS for phones** on (see above), the QR code and link are in HTTPS and this Chrome setting is not needed. On iPhone, Safari has no Web Bluetooth: use the Bluefy browser. (The [beacio](https://apps.apple.com/app/id6761301368) Safari extension, iOS 18 or later, should also work with the HTTPS address; not tested with a Dwarf yet. The page holds your Wi-Fi password: allow the extension for the app's address only.)

### Pairing a new Dwarf from the phone
When the PC is too far from the Dwarf for its Bluetooth, or has none, the same page pairs a new Dwarf. Create its Site first, with the Wi-Fi network (Sites page). Then on the app's **+** page, open **Pair from the phone** and scan its QR code: in the **Add a new Dwarf** card, give it a name, choose the Site and tap **Pair**. The phone sends the Site's Wi-Fi to the Dwarf over Bluetooth, and the app saves the Dwarf with the IP it got. The phone must be on the same network as the PC.

### Programs
The program editor builds a JSON session file — the same format the scheduler consumes — covering goto (solar/manual/none), calibration, EQ Solving, camera setup, capture duration, an optional scheduled end time (stop the capture at a given time if the requested count isn't reached yet — handles crossing midnight correctly), and Mosaic (framing scale on each axis, shots per panel). Save a program to run it immediately, or schedule it for a specific date/time (with a calendar/clock picker, and a "now + 5 min" shortcut on schedule editing); the scheduler runs in the background regardless of which page you're looking at, and retries a failed step a configurable number of times before giving up.

A manual goto takes RA / Dec as decimal values or in the usual notations (`18h 13m 40.3s`, `18:13:40.3`, `-17° 36' 06"`, `-17:36:06`). The Programs page's **Results** tab has a **View** / **Check** button on each finished run (see below), and a **Force resume** button on a failed run when the Dwarf is still capturing its target. The Program page lists the newest programs first, 20 at a time ("Show more").

### Variable stars: eclipsing binary minima
Optional: turned on with the half-filled circle button at the top right of the Programs page (off each time the app starts, kept on for the rest of its run once clicked — it also loads the stars' elements). The program editor's **Eclipsing binary minimum** button (next to *Pick from catalog*, manual goto) then lists the next minima of eclipsing binaries visible from the Dwarf's site over the coming nights: time of minimum (site time), primary (I) or secondary (II), altitude, and the capture window around it — half the eclipse plus 30 min on each side when its duration is known, else ±1.5 h — with whether the whole window is dark and high enough. A click makes it the program's target: star, RA/Dec, a description carrying the predicted minimum (and its HJD), start and end time, and the image count filling the window.

The stars and their elements (epoch, period, magnitudes, type) are in `eclipsing_binaries.json` (working folder): about thirty bright Algol-type stars a Dwarf can measure come with the app, with their elements from the [AAVSO's VSX](https://www.aavso.org/vsx/) (`assets/eclipsing_binaries_seed.json`, no wait nor Internet needed; **Update from VSX** refreshes them); any other star can be added by its VSX name (fetched from VSX, Internet needed), or with an epoch and period of your own (e.g. the Krakow up-to-date linear elements), which are kept over VSX's. Predictions are corrected for the light time to the Sun (VSX epochs are heliocentric).

The measurement itself is done afterwards in [Siril](https://siril.org) (light curves with AAVSO comparison stars) or [AstroImageJ](https://www.astro.louisville.edu/software/astroimagej/), on the session's raw FITS — imported from the Dwarf with Dwarfium Scope Archive. Use short exposures and a moderate gain so the star is never saturated (see *Exposure check* below), and measure the green channel (AAVSO band TG) of these colour sensors.

### After the session and end of the night
After a capture the Dwarf stays on its end-of-session screen, still tracking. The **Scripts** tab's card sets, per Dwarf:
- **Leave the end-of-session screen** N minutes (5 by default) after each capture — a program of this app, one started from the Actions, or the Dwarf's own schedule while connected: Go Live, and Stop goto (the tracking) if ticked. A program can override it in the editor (*After the session*); nothing is done after a program you stopped yourself.
- **End of the night**, X minutes after the last capture: **close the lenses** when the next planned activity is more than 15 min away, or **power the Dwarf off** — only when nothing at all is planned any more (programs in ToDo, tasks of the Dwarf's own schedule, a schedule waiting to be sent), since a remote Dwarf can't be switched back on. Neither while a schedule of the Dwarf itself is planned or waiting to be sent: it must stay on and as set up (it sleeps when idle and wakes before its tasks). The lenses are always closed before powering off (a Dwarf powered off while tracking keeps them open). The card shows the estimated time.
- The **initial position**: the Pitch position saved after each successful calibration of a program (or with *Save position* in the Actions). A program's *Start position* can go back to it before its other steps (Pitch reset, then to the saved position — e.g. a Dwarf powered off in the morning and put back without touching its axes) or to the polar position; when this app closed the lenses, the next program goes back to it anyway. On D2 / D3 the Rotation axis is saved and restored too (the night's last goto turned it); on the Mini only the Pitch (its Rotation axis can't be reset). To save it by hand, point the Dwarf by hand or with the joystick, then *Save position*: its axes are reset first (a reset goes to the limit and comes back), since the Dwarf gives a motor position only after a reset.

With **Bulky accessory mounted** ticked (a cap, a thick filter holder on a D3 — folding the Pitch could make it touch; a Pitch reset folds it too), nothing folds the Pitch automatically and those Actions ask for a confirmation.

Dwarfium Lite must be running and connected for these; a delay in progress is lost if it restarts. Settings in `end_of_night.json`. Needs dwarf_python_api 3.1.6 (closed position per model).

### On-device shooting schedule
Separate from this app's own program scheduler above, a Dwarf can also hold its own native shooting schedule (the same mechanism the official DwarfLab app's own scheduling feature uses). A device's control page shows every schedule currently stored on it — status (planned, with its date/time range; in progress; completed; expired), and per-target progress — with a delete action per schedule, and a **View** button on a completed task or a **Check** button on a failed or interrupted one (orange for error -1, the window ending while the stack is usually saved). A schedule built elsewhere and waiting to be sent (e.g. while the device was offline or busy) shows as a banner you can sync immediately or discard once the device is reachable.

### Session explorer
Each device's control page links to an **Astro Sessions** explorer: a grid of thumbnails pulled directly from the Dwarf's own on-device album (no separate app or cloud account needed), sorted most-recent-first. Click a thumbnail for a large view with the session's target, capture date, exposure, gain, and IR filter, a JPG / PNG download menu (the stacked.jpg, or the Dwarf's own 16-bit PNG when present — in the native window a Save dialog), and an **Archive in Dwarfium Scope Archive** button.

### Exposure check
After a short test session (5 images are enough), **Check the exposure** in the explorer's large view, or in the View / Check dialog, tells whether a star is saturated and how long the exposure can be at that gain. Five raw FITS are read from the Dwarf (about 17 MB each on a Dwarf 3) and the first one is shown: click the star. Its peak is measured on the green channel in each image and compared to 3300 ADU (the sensor's 12-bit data are not linear well before 4095); the answer is the longest exposure this Dwarf has that keeps the peak under 80 % of it. Above 3300 ADU but not clipped, the exposure given is approximate. If the star is saturated (4095 ADU), do another test with a shorter exposure or a lower gain. For a variable star, keep a margin: the answer holds for its brightness during the test. Not for mosaics. Siril isn't needed; the comparison stars aren't checked.

### Megastack
The Dwarf stacks several of its own sessions of a target together — or restacks a single one — into `Astronomy/RESTACKED/`, like the official app's megastack: its raw FITS must still be on the Dwarf. Start it from the explorer's **Megastack** button (top right): only the sessions that can be stacked are shown, grouped by target; tick one or more of a target (single captures or mosaics, not mixed — filters can be mixed), then **Megastack**. [Dwarfium Scope Archive](https://github.com/stevejcl/dwarfium-scope-archive) asks for it the same way (its Explore page, `POST /api/megastack`).

It runs as a program: the sessions' FITS are checked over FTP (a mosaic's in its panels' subfolders), then the Dwarf's own check (binning, dark frames — its refusal shown with the reason), then it is followed to its end — "Megastack in progress · 436/598 · 399 stacked" on the home screen card, the device page and the watch page, the stack growing in the Tele view — and its total exposure is read from the result's FITS. The Dwarf does nothing else meanwhile: a due program waits, the end of the night does nothing, also for a megastack started by the official app.

### View / Check: what the Dwarf saved
For a finished program or native schedule task, **View** (success) or **Check** (failure) finds the session in the Dwarf's album (target name and time window) and reads its `shotsInfo.json`: images stacked / taken, integration time, stacked thumbnail. Nothing is polled: one album listing and one small JSON over HTTP, on click only. The result is kept (`task_check_cache.json`), so the stacked / taken counts then show directly in the device page's task list, the Programs page and the Program page.

### Dwarfium Scope Archive
With [Dwarfium Scope Archive](https://github.com/stevejcl/dwarfium-scope-archive) V3.4.0 or later, set its URL and this Dwarf's **Dwarf Id** (its id in Scope Archive) on the device's Settings page. Then:
- **Archive in Dwarfium Scope Archive** (explorer's large view, View / Check dialog, Program page) opens Scope Archive's import page for that session: it says first if the session is already backed up, then reads and registers only that session from the Dwarf (USB or FTP) and opens its Transfer page with it preselected, where you pick the backup drive and start the copy.
- The device page links **Config · Sessions on the Dwarf · Backed-up sessions** open the matching Scope Archive pages for this Dwarf.

When Scope Archive runs as an app, the pages open in its own window (brought to front on Windows), with its system folder dialogs; otherwise in a browser tab.

This app says hello to Scope Archive every 30 s: its buttons above are greyed while Scope Archive isn't running, and Scope Archive (V3.4.2 or later) knows where this app is. Its **Recommended tonight** page then has a 📅 button on each target: it opens this app's **Plan a target** page (`/plan-target`) with the target and its best slot tonight, or with its "tonight's plan" list (up to 5 targets, chained over the night, slots editable) — pick the Dwarf, a **program** (saved on the Programs page, run when the Dwarf is armed) or a **native schedule** sent to the Dwarf, the exposure, gain and filter, then send.

### Milky Way mosaic planner
A page of the app itself (same header, language and light / dark mode as the other pages) — open `/mosaic-planner` (from the grid button of a Dwarf's Programs page, or from a phone or a desktop browser; `?dwarf_uid=` selects a Dwarf and `?lang=fr` or `?lang=en` shows the page in that language without changing the app's language; the former `/mosaic-planner-en` and `/mosaic-planner-fr` links redirect there). Pick a Site from the dropdown or use the browser's own geolocation, and it draws a twilight-aware sky chart with the galactic plane, lets you center a mosaic grid sized to a chosen Dwarf's own Wide field of view (EQ or Alt-Az framing), and schedules each tile's exposure/count/duration across the night. Each tile also has a one-tap Moon check — position, altitude, and phase (illumination %) at that tile's own scheduled time — so you can see how much moonlight a given frame will pick up before committing a whole night to it. Once you're happy with the plan, sending it queues every tile straight into this app's own scheduler, one program per tile, with no need to build each one by hand in the program editor.

### Watch mode
`/watch` is a separate, read-only dashboard meant for someone to look at your session without being able to touch it — no capture, connect, disconnect, or settings controls exist anywhere in this mode's code, so there's no path by which opening it could ever send a command to a device. Useful for sharing progress with someone else on the same network (or just for a second screen) without worrying about a stray tap changing a setting mid-capture.

### Logs
A dedicated `/logs` page tails the shared log file live, with a text filter — useful for anything the on-screen step trace doesn't cover in enough detail.

### Adding a language
The interface texts live in `components/locales/<code>.py` (`en.py` is the reference; a key missing elsewhere falls back to English). Languages are found at startup: no code change is needed to add one.

1. Create the template from English: `python tools/check_i18n.py --new de "Deutsch"` writes `components/locales/de.py`, every value marked `# TODO`, with `ENABLED = False` (not offered yet).
2. Translate the values (keep `{placeholders}` such as `{name}` as they are) and remove the `# TODO`s as you go.
3. Set `ENABLED = True` and restart the app: the language button of the home page (EN / FR) becomes a menu listing every enabled language.
4. `python tools/check_i18n.py --lang de` lists the keys still missing or identical to English.

With the packaged app (no Python needed), the locale files are also next to the executable in `components/locales/`, and that folder is read first: copy `en.py` there as `de.py`, set `LANGUAGE_NAME = "Deutsch"` and `ENABLED = True`, translate, and restart. Send the finished file to have it included.

The Program page and the Milky Way mosaic planner exist in English and French only; other languages show their English version.

## Architecture

```
astro_dwarf_session/          (this repo)
├── astro_dwarf_ui.py         # entry point (NiceGUI + native window)
├── dwarf_session.py          # session-execution logic (goto/calibration/EQ/capture/Mosaic, scheduled end time)
├── device_registry.py        # loads known devices' config.py/config.ini pairs at startup
├── device_provisioning.py    # creates a new device's config.py/config.ini (BLE pairing template, or the no-BLE wizard's full write)
├── site_registry.py          # Wi-Fi + location "Sites", reusable across devices
├── pending_schedules.py      # on-device shooting schedules queued while offline/busy
├── components/                # UI building blocks + the scheduler
│   ├── scheduler_runner.py    #   runs one program, step by step
│   ├── scheduler_loop.py      #   background timer that picks up due programs
│   ├── program_editor.py      #   the program-builder form
│   ├── dso_catalog.py         #   DSO catalog shared with Dwarfium Scope Archive (assets/dso_catalog.json)
│   ├── sky_altitude.py        #   target/Sun/Moon altitude over a night (no astropy)
│   ├── target_planner.py      #   catalog picker dialog + altitude chart / best slot
│   ├── schedule_editor.py     #   builds a shooting-schedule task list to sync to the device
│   ├── camera_stream.py       #   live HTTP/RTSP camera preview, one collapsible panel per camera
│   ├── device_card.py         #   the dashboard's per-device "mission control" card
│   ├── site_picker.py         #   Site dropdown + inline "create a Site" dialog, shared by pairing/manual config/settings
│   ├── datetime_picker.py     #   calendar/clock popup inputs, shared across the program and schedule editors
│   ├── geolocation.py         #   browser-based "use current location" button
│   ├── api_routes.py          #   /api/dwarfs + /api/schedule + /api/program + /api/sites, for the external target-catalog page and the Milky Way mosaic planner (incl. auto load-balancing across same-model devices)
│   └── ...
├── pages/                     # one file per route (dashboard, session, programs, explorer, settings, pairing, manual_config, sites, watch_dashboard, watch_device, logs)
├── images/                    # device-model icons shown on the dashboard
├── assets/themes/            # one CSS file per UI theme (+ base.css: the structure, palette.css: the default colours); drop a file here to add a theme (see components/themes.py)
├── assets/mosaic_planner.html, program_schedule.html   # the Milky Way mosaic planner (/mosaic-planner) and the combined programs page (/program-schedule); texts in components/locales
└── dwarf_python_api/          # device-control library (WebSocket/protobuf + HTTP), a separate project
```

Session JSON files move through `Devices_Sessions/<device>/Astro_Sessions/{ToDo,Current,Done,Error}/` exactly as before — but for each device

### Multi-device model
Every paired Dwarf gets its own `DwarfSession` (own connection, own event loop, own cached state) inside a single process-wide `DwarfManager` — so the dashboard, a program running on one device, and live camera control on another can all happen at once without cross-talk between devices.

## Troubleshooting

- **A device shows "Disconnected" but the Dwarf's own status light is solid**: give it a few seconds — the app validates the connection with a real round-trip to the device rather than trusting the raw socket state, since a socket can look open while the device stopped actually responding.
- **Video preview issues**: the live camera preview needs the Dwarf's own HTTP stacking endpoint (`http://<dwarf-ip>:8092/mainstream` for tele, `/secondstream` for wide) — confirm the device is reachable at that address.
- **Windows async warnings** (`ConnectionResetError [WinError 10054]`, `_ProactorBasePipeTransport`): harmless asyncio/Windows noise, already suppressed at both the device-connection layer and the app's own web server.

## See also

**[Dwarfium Scope Archive](https://github.com/stevejcl/dwarfium-scope-archive)** — a companion tool for archiving and browsing completed Dwarf sessions via USB/FTP, without going through the device's live network API at all. Both apps share the same DSO catalog (`db/dso_catalog.json` there): if Dwarfium Scope Archive is installed in a folder next to this one (`dwarfium-scope-archive/` or `DwarfiumScopeArchive/`, or pointed to by the `DWARFIUM_ARCHIVE_DIR` environment variable), its catalog is used automatically, otherwise the copy shipped in `assets/dso_catalog.json`. Built on the same NiceGUI foundation as this app; a session can be archived there straight from here (see [Dwarfium Scope Archive](#dwarfium-scope-archive) above).

## Contributing

Issues and pull requests welcome — this project leans heavily on real-hardware testing (network captures, direct device testing across Dwarf II/3/Mini) rather than guesswork, so bug reports with a log excerpt are especially useful.

## Notes

Clear skies and good luck — the Dwarf will work for you.

## License

MIT -- see [LICENSE](LICENSE).
