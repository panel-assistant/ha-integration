# Changelog

All notable changes to this project will be documented in this file.

Each section is what Home Assistant shows in its update dialog: a short, friendly summary, a few highlights and a link to the full notes on [panel-assistant.io](https://panel-assistant.io/go/release-notes). The full notes, including every pre-release, are kept on the website. From 1.0.0 onward; earlier sections are the full notes as they were released.

## 1.1.0-rc2

- **Switch the digital outputs on a ZX-SMT156.** With the 1.1.0-rc2 app, IO-1 and IO-2 appear in Home Assistant as **Output 1** and **Output 2**, separate from the relays. Thanks to [darktime78](https://github.com/darktime78) for [the switches and their names](https://github.com/panel-assistant/ha-integration/pull/65).
- **See what a panel is showing.** Two new entities, both off until you turn them on: **Screenshot**, a camera that takes a new picture each time it is asked, and **Current page**, the dashboard page on the panel's screen. Current page needs the built-in renderer, not the Companion app. Anyone who can see the Screenshot entity can see the panel's screen. Panels need the 1.1.0-rc2 app.
- **Choose a panel's home dashboard from a list.** A new entity, **Choose home dashboard**, lists the dashboards that the panel's account can open. An automation can now change it without a typed path. It is off until you enable it on the panel's device page. The Home dashboard text entity stays.
- **Talk through a panel.** With Home Assistant 2026.11 or newer, open the camera of a panel with a speaker and tap Start talking: the panel plays your voice as you speak. First turn on the panel's Camera setting, and Two-way audio under Settings, System, Labs. Open Home Assistant over HTTPS. The panel needs the 1.1.0-rc2 app.
- **A panel's camera closes sooner.** Opening a panel's camera in Home Assistant first takes a still picture, and that kept the camera and its light on for a minute. It is now 15 seconds.
- **A panel that can no longer sign in says so.** When Home Assistant refuses a panel's sign-in, Repairs now names the panel and tells you to sign it in again. Before, the panel could look fine in Panel Assistant. Panels need the 1.1.0-rc1 app or newer. Panels need the 1.1.0-rc1 app or newer.
- **Keep every entity a dashboard has used.** The Entity filter page has a new switch for each dashboard, **Keep every entity**, off by default. With it on, panels with Entity filtering on still receive an entity after you take it off the dashboard. **Clear learned observations** removes the kept ones.
- **An update that won't fit is stopped before it starts.** Panel Assistant checks a panel's free storage first, says what to do when there isn't enough, and warns you in Repairs before a panel gets that full. Panels need the 1.1.0-rc2 app to report how much they can take.
- **A warning when a panel writes too much to its storage.** Heavy writing wears a panel's storage out early. A new sensor, **Written to storage per day**, appears after about a day on panels that can report it. If the average over several days is too high, a Repair says so and what to do. It goes away once the panel writes less.
- **A new version shows soon after a power cut.** When Home Assistant started before the internet was back, panels could look up to date for six hours. It now looks again every 15 minutes until it gets an answer.

- **A new panel can take over from a broken one.** When a panel no longer answers, or you deleted it in the last 30 days, adding a new panel over the network asks whether it replaces the old one. Say yes, and the old panel's name, area, entities, history and automations carry on with the new one. You can undo it for 30 days, under Configure on the new panel. Panels deleted before this version are not offered.
- **Panels your other integrations know are found for you.** Panel Assistant now looks once after each start of Home Assistant, at least 15 minutes in and only while it is not busy. It checks the devices that Fully Kiosk, Shelly, ESPHome and the Home Assistant Companion app know, and shows the panels among them under Discovered. For a panel that only the Companion app knows, first turn on that app's Wi-Fi IP address sensor, and network debugging on the panel. To turn the search off, open Panel Assistant in the sidebar, choose All panels, then Settings, and turn off Look for them after Home Assistant starts. A choice you already made is kept.
- **Turn on local HTTPS without editing YAML.** New panels then open Home Assistant at a secure address. A dashboard needs that to use the panel's camera, for example. Open **Configure** on any panel and choose **Local HTTPS**. It is off by default. It applies to panels you add afterwards; the others keep their address. If you had it in `configuration.yaml`, it stays on. Turning it off disconnects the panels that use it.
- **Turn on the Bluetooth proxy for every panel at once.** One switch in All panels → Settings has your panels pass the Bluetooth signals they hear to Home Assistant, for sensors and room presence. It starts off. Panels you add later join in, panels that already have it on keep it on, and any panel can still have its own setting. Each panel needs Android's permission once: open Panel Assistant on it and tap Bluetooth permissions. The card names each panel that is on but not listening, and says why. Panels need the 1.1.0-rc2 app to follow it.
- **Set dark mode, touch sound, boot chime and kiosk lock for every panel at once.** They are in the System card in All panels → Settings: Dark mode, for Android 9 and older, and Touch sound. Silence boot chime and Lock Android to dashboard are among its advanced settings and need a rooted panel. A panel can still have its own setting; the card names each panel that differs, and Reset puts it back in line. Panels need the 1.1.0-rc2 app to follow them.
- **Choose whether Shelly's buttons show over your dashboard.** On a Shelly Wall Display, open **Configure** on the panel and choose **Shelly's buttons**. **Hidden** is the default, and **Shown** now survives app updates. If the buttons still cover the dashboard, submit **Hidden** there. The panel may first ask you to allow Home Assistant.
- **Connect to Bluetooth devices through your panels.** With the Bluetooth proxy on, Home Assistant can also connect to devices near a panel, not only listen to them, for integrations that need a connection. It chooses the panel or adapter with the best signal, and its Bluetooth page shows how many of a panel's connections are in use. A panel holds two or three connections at once, depending on its Android version. Devices that must be paired first are not supported yet. Panels need the 1.1.0-rc2 app. A panel on Android 12 or newer may need one more permission first: tap Bluetooth permissions on it.
- **Broadcast to your panels from a phone or browser.** A new Broadcast card for your dashboards: choose the areas, hold the button and speak. The chosen panels play a short chime, then your voice while you are still speaking. When you let go, the card says how it went in each area. The device you speak from must open Home Assistant over HTTPS, because browsers only allow the microphone there. A panel plays at its current volume, so a muted panel stays silent. To add the card, open “By card” in the card picker and search for Panel Assistant Broadcast, or use `type: custom:panel-assistant-broadcast`.
- **Only the panel that heard you best answers.** When several panels in one area hear the same wake word, the one that heard it best answers and the others stay silent. Before, the first to react answered, and the others could still chime. A panel that is the only one in its area answers just as quickly as before. Panels need the 1.1.0-rc2 app.
- **You can hear that Assist is working on it.** A panel plays a quiet sound from the end of your command until the answer starts. A muted panel stays silent. Turn **Thinking sound** off on one panel's Configure page, or for every panel under All panels → Settings. Panels need the 1.1.0-rc2 app.
- **A long answer is no longer cut off in the middle.** When Assist stopped speaking for more than ten seconds to look something up, the panel gave up on the rest of the answer. It now waits up to 15 seconds.
- **Home Assistant can check the wake word first (thanks, @dankocrnkovic, [#245](https://github.com/panel-assistant/android/issues/245)).** With Next-generation voice on in Home Assistant Labs, you can say the wake word and the command in one breath. If Home Assistant rejects the wake word, the panel stays silent. It needs Home Assistant 2026.12 and the 1.1.0-rc2 app.
- **A broadcast says who is speaking, and which areas played it.** While you speak, each panel's dashboard shows your Home Assistant name, as in “Broadcast from Alex”. Afterwards the Broadcast card says Played for an area whose panels confirm the sound came out, and Muted where they were muted or their volume was at zero. If only some panels in an area missed it, the card names them. An area with a panel that cannot confirm it still says Sent. Panels need the 1.1.0-rc2 app for this.
- **Broadcast from a panel.** The Broadcast card on a panel's own dashboard now works too: hold the button and speak, and the other rooms hear you through that panel's microphone, with no HTTPS needed. They show the panel's name, as in “Broadcast from Kitchen”. For a broadcast, the microphone opens only while someone is touching that panel's screen, and closes when they let go. Nothing in Home Assistant can start a broadcast from a panel. The panel needs the 1.1.0-rc2 app.
- **Call a room and talk.** The Broadcast card has a second button, Call, on panels, phones and computers. The chosen panels ring and show who is calling. When someone presses Answer, you both talk hands-free until one of you hangs up. If the panel at either end has its camera on, the other end sees its picture. The first panel to answer takes the call and the others stop ringing. A timer that finishes during a call sounds once, and rings on after you hang up; answering a call stops a timer that is ringing. A phone or computer must open Home Assistant over HTTPS. Panels need the 1.1.0-rc2 app.
- **The Broadcast card is easy to find and edit.** In the card picker, open “By card” and search for Broadcast or Panel Assistant: the card shows there with a live preview. It has one tile for each area, covering every panel in it, and a button that turns red while you speak. How the broadcast ended shows on the area's own tile. Editing the card opens a form instead of YAML: its title, which areas it shows, Compact, which puts a card with one area on a single line, and Icons only, which shows the button as a megaphone beside the title.
- **Panels add far less to Home Assistant's history.** CPU, memory, temperature, humidity, Wi-Fi signal and proximity readings are stored when they really move, and light level whenever it changes. Otherwise the stored value is repeated about every five minutes, instead of up to twice a minute. "Unknown" is stored once. **Panel free storage** moves in steps of 50 MB, and keeps its figure through a short connection drop. This works with every installed version of the app. Graphs of these sensors are a little coarser. An automation that relies on a panel sensor repeating the same value every minute now runs about every five minutes.
- **Panel Assistant holds up Home Assistant less.** Panel Assistant worked through a panel's whole device profile each time it wrote the panel's status, and up to 15 times over when an update was on offer. That could hold up everything else on the server for a quarter of a second or more. It now does this only after a restart or when the profile changes.
- **Ask the developer.** One place to send a problem, an idea or a thank-you, under the same name everywhere: a button and a Community menu entry in the sidebar, Repairs, and each panel’s Configure menu. In the sidebar you can write a message and send it with a report on the panel you have open. Automatic sends it privately and gives you a reference to quote on GitHub or Discord; Manual gives you the text to copy. It replaces Send to the developer and Support report. Owner hardware report is now called Share hardware details.
- **An update no longer mixes two versions before the restart.** Until you restarted Home Assistant, the sidebar could already be the new version's, so some buttons failed. From the next update on, it stays on the old version until you restart.
- **The menus on All panels are readable again.** The tab bar covered the first entry of the menu that was open above it.
- **A panel's page always arrives with its styling.** In the sidebar, a panel's page could come up as bare text and links, with buttons that did nothing, and stay that way until you loaded it again. Each page now arrives whole, or Panel Assistant says that the panel could not be opened and tries again by itself.
- **Reloading a panel while it installs an update no longer makes the update fail.** The panel updated, but Home Assistant said it had not, and skipped the browser-engine part.
- **Choose whether a panel keeps listening after a question.** When Assist asks you something, the panel listens for your answer without the wake word. To turn that off, open Settings, Devices & services, Panel Assistant, choose **Configure** on the panel, then **Voice**.
- **Install on a Tuya TPA10 that refuses ADB installs (thanks, spsneo and Jonnyboyraver).** Firmware 3.6.023 blocks every install sent over ADB, so both installers stopped with an unhelpful error. They now open the panel's own Files app and tell you what to tap, then finish the setup as usual. Later updates should then need one tap on the panel. This follows the two owners' reports; if you try it, please say how it went.
- **Join Wi-Fi while you install over USB.** If a new panel has no network, the USB installer now asks for your Wi-Fi network and password. The panel joins, and setup carries on in the same window. If your network is not listed, choose **Other network** and type its name. Home Assistant remembers the network and password and fills them in for your next panel. **Forget saved Wi-Fi** in that window removes them.
- **A new panel with an old browser engine can finish its setup.** Some panels, such as an NSPanel Pro on old firmware, have a built-in browser engine that is too old for your dashboard and cannot be updated. Installing Panel Assistant on one now also puts on the app that brings its own browser engine, when the panel supports it and has room, so setup no longer waits forever. If setup is still stuck for that reason, the Repair says so.
- **Some panels get an app with its own browser engine.** It draws the dashboard with GeckoView instead of Android's WebView. An app update can bring it to an Amazon Fire HD 10 (11th gen), or to a Sonoff NSPanel Pro or Tuya TPA10 that cannot take the WebView update. With GeckoView, panel notifications do not work and video calls send sound only. **Renderer for next update**, on the panel's card in All panels, shows which engine comes next. To keep WebView on a Fire, choose it there before you update the app.
- **Closing the install dialog leaves the install running.** Closing it at the wrong moment stopped a running install, and 15 minutes later a Repair asked you to check the panel.
- **An update cut short no longer takes up the panel's storage for good.** When an update over ADB lost its connection halfway, the app file it had copied could stay on the panel. Every new try added another. An update now leaves at most one, and it goes when Panel Assistant next uses ADB to update or remove the app. The browser installer also tries again if it was cut off while removing the file of an earlier install.
- **Trouble with one install leaves the others running.** While several panels were being installed, a cancel or a disk error at the wrong moment for one of them could stop the rest halfway.
- **An install's Repair goes once the panel is back.** After a reinstall whose app was slow to start, Repairs went on saying that Home Assistant could not reach a panel that worked.
- **See your Assist timers on the panel.** While a timer that you set by voice on a panel runs, that panel shows its countdown in a small notice at the top of the dashboard. This needs the 1.1.0-rc2 app. You can also choose how long a finished timer rings, from 1 to 60 minutes. Open Settings, Devices & services, Panel Assistant, choose **Configure** on the panel, then **Voice**. A finished timer now also stays quiet when you stop it during its first ring. Before, it rang again. It no longer cuts off a command you give just before it rings, the answer to it, or a broadcast.
- **Try again keeps working however often you press it.** After about 16 tries that could not start, for example with the panel switched off, Try again on a failed install stopped working for good, even with the panel back on.
- **Try again says when the panel is offline.** On a failed update, pressing it with the panel offline brought the same menu straight back, with no word that nothing was sent.
- **A failed install's Repair always opens.** When Home Assistant could not read its saved installs, the Repair showed an error instead of opening, so it could not be cleared.
- **Try again no longer reports a failure after it worked.** When it reinstalled the app on a panel you already have, it said that Home Assistant could not finish adding the panel.
- **No promise that touch wakes every panel.** The proximity setup Repair and the Gestures card said a touch always wakes the panel. Some panels, such as the Lenovo ThinkSmart View, do not wake on touch when Android is asleep.
- **Removing the app gives the panel its own screen timeout and sounds back.** Where Prevent idle dim or Silence boot chime was on, the panel kept a screen that never timed out, or stayed muted, after the app was gone. The values it had before are now put back first, on panels that are connected.
- **Pick a built-in profile for a panel matched to the wrong hardware.** The profile menu under Your panels listed only the built-in profiles that match the panel, so a wrongly matched panel could not be corrected there. The others the panel accepts are now listed below them, under Does not match this panel.
- **Finish setting up is clearer and gets stuck less often.** Setup no longer keeps closing the screen where Android asks which home screen to use. If Android's own first setup is unfinished, you are asked to finish that first. If Home Assistant may not use the panel's address, such as a public one, it now says so. With the 1.1.0-rc2 app, setup also finishes on a rooted panel that keeps its own home screen. The notice about that now goes once you make the panel app the home screen.
- **Finish setting up remembers why it stopped.** After a restart of Home Assistant, the report you copy or send from its Repair still says where the last try stopped and why. Before, the restart left it empty.
- **The removal help page no longer shows the wrong firmware for a Shelly.** It showed Android's build number, which never changes on a Shelly, instead of the version of the Shelly software.
- **Remove from this panel works after a reinstall.** If an earlier removal had stopped partway and the app was then reinstalled, every later try said that a different device answered.
- **Update Repairs end once the panel runs what they asked for.** After several failed or cleared updates in a row, a Repair could stay although the panel already ran a newer app. An old update could also keep your other panels waiting. Try again could update only the browser engine and leave a newer app on offer uninstalled.
- **Clear error once is enough.** When only the browser-engine part of an update was unfinished, the Repair came back within half a minute and had to be cleared again.
- **Panel pictures no longer go missing after a restart.** The cards on All panels could show plain icons instead of your panels' pictures for an hour or more after Home Assistant started. If the pictures cannot be fetched, the open page now tries again within a few minutes.
- **A Meta Portal that is already set up is not asked again.** After an update, the Finish setting up Repair stays away from a Portal that still has the settings Panel Assistant gave it, even with USB debugging off. It still appears when Meta's screensaver or Meta's app check has been turned back on. Portals need the 1.1.0-rc2 app.
- **A Meta Portal that refuses updates says why.** When a Portal's own app check refuses an update, its Repair now says so and what to do. After those steps, Try again installs the update over network debugging and runs the Portal setup again. With the 1.1.0-rc2 app, Finish setting up also says when the Portal setup is not in place. Before, the Repair only said that the update had not finished.
- **Use the sidebar with a keyboard.** After you press a button, you stay where you were instead of going back to the top of the page. On a panel's own pages, this needs the 1.1.0-rc2 app. Tab now moves on from the profile editor (Ctrl+] indents, or Cmd+] on a Mac). On a panel's screenshot, move the cross with the arrow keys and press Enter to tap there.
- **No more notices for Companion app updates.** Home Assistant listed a new version of the Companion app on a panel as an update, but could not install it. The Companion app entity now goes away by itself when the panel next connects. You can still choose a Companion version on the panel's Install page.
- **A failed update shows on the panel's card.** The card on All panels stayed green while Repairs already had an error for that panel. It now says the panel needs attention and takes you to the Repair.
- **An update stays on offer when one download fails.** When one small file of the newest release could not be fetched, every panel said it was up to date for up to six hours. The update now stays on offer, and a new release that could not be read is tried again within minutes.
- **Quick volume presses all count.** Pressing volume up twice in a row on a panel's media player could raise it by one step only.
- **Players in the room come back after a conversation.** A player that can only mute, and was switched off while Assist was speaking, stayed muted when it came back on. And when a panel lost its connection during a conversation, the players around it could stay quiet for up to two minutes. A volume you chose during a conversation is also kept when you say the wake word again before it is over. And when you say it just before an answer starts, they no longer play at full volume all through the new conversation.
- **A conversation you close is over at once.** When you closed a conversation just as the answer was about to play, the panel's Assist entity could stay on **Responding** until the next one.
- **All panels shows the newest facts.** "Last seen" keeps counting on an open page, the screenshot follows the last button you pressed under it, and an old brightness error goes away.
- **Restarts read as restarts.** The Status sensor no longer says Unavailable for a moment when a panel returns from a long restart. When you restart Home Assistant from the icon beside the version in the sidebar's title, its card now says that Home Assistant is restarting. A press on a panel's page closes that card.
- **Messages go when they are done.** On All panels, a finished message such as "Saved" or a failed backup no longer waits for you when you come back to the page later. An unsaved form keeps the reason it was not saved.
- **Cards say which panels are still waiting.** The Voice card now names a panel that has not started to use the shared voice settings yet, and leaves out panels with voice off. An open settings card also updates by itself when such a panel catches up.
- **A restore tells you how it ended.** The result stays in view, a refused preview gives the panel's own reason, and a failed backup mentions free storage space on Home Assistant.
- **The Profiles page keeps a finished Check.** Applying a profile to another panel no longer wipes the result of your last Check.
- **An update offer is right again after a failed update.** When an automatic update, or Try again in Repairs, did not finish, the panel's update entity could offer an older version instead of the newest one.
- **Finish setting up works after you clear an update error.** If you chose Clear error for an update that never answered, then installed an older version, Finish setting up could refuse Submit. It could also disappear when Home Assistant restarted.
- **A USB install recovers from a damaged copy.** If the copy of the app on the panel was damaged or gone, every new try stopped with the same error. The next try now copies the app again.
- **The USB installer names the pulled cable.** It said that something went wrong and asked you to keep the panel plugged in. It now keeps saying that the panel was disconnected.
- **A motion sensor you enable is used at once.** On older Home Assistant versions, a panel that follows the sensors of its room could miss a sensor that you had just enabled.
- **A Shelly X2i dashboard closed just after reconnecting comes back.** If Shelly's app closed the dashboard shortly after the panel reconnected, Panel Assistant did not bring it back. Now it does.
- **An address that cannot exist is refused as such.** Adding a panel with a mistyped name and a port ended in an unexpected error.
- **A Shelly display installs beside another home screen.** If the panel kept Shelly's own app or another launcher as its home screen, every try used to stop at the last check. The install now finishes. Once setup is done, Panel Assistant becomes the home screen if the panel allows it; otherwise the other app stays. If an install does fail there, the Repair names the app that is the home screen.
- **The sidebar keeps your place.** When a panel restarted, or Home Assistant changed its theme or language, the open Configure, Setup, Entities or Install page went back to the panel's first page. It now comes back to the page you were on. Text you had typed but not saved is still lost.
- **The entity filter keeps up with you.** A choice made while the page refreshed itself could snap back unsaved, and the result of a save disappeared at once.
- **Live cards return with the panel.** After a panel lost its connection for a moment, the live cards on its page could wait up to half a minute before they came back.
- **One unanswered prompt no longer holds up your other panels.** With automatic updates on, a panel that asked for a press of Install and got none stopped the update of every panel after it. Now only that panel gets a Repair, once it runs a 1.1 app.
- **A new panel takes your wake words.** On a home that came from 1.0, adding a panel could make every panel answer to Okay Nabu and turn the stop word back on. Once your panels share their wake words, a panel you add takes them and changes no other panel.
- **A device you ignored is not one of your panels.** When you pressed Ignore on a device under Discovered, Panel Assistant still showed it as a panel that was offline, on All panels and in its menus. It now leaves it out.

## 1.1.0-rc1

- **Battery entities for battery-backed panels (thanks, deadlypantsd).** Panels with a real battery expose level, charging status, external power, temperature and health in Home Assistant; wall-mounted panels without a real battery stay clean.

- **Panel logs resume after a Home Assistant restart.** Compatible panels can retain pending logs and replay them after reconnecting. Panel Assistant remembers accepted batches across restarts so a lost acknowledgement does not write those records again.
- **The sidebar shows when Panel Assistant has an update.** An icon beside the version in the sidebar's title says when a new release is available, or when an installed update is waiting for Home Assistant to restart, with a button to install it or restart.
- **Two more panel settings as entities.** Each panel offers Hide Android system bars (a switch) and Touch inactivity delay (a number, in seconds) as configuration entities, created disabled.
- **Auto sleep asks less of Home Assistant.** Panel Assistant works out each room's presence sensors and their week of history once for every panel, instead of each panel reading Home Assistant's registries and history itself after almost every change.
- **Send a report from a Repair that keeps failing.** When a Repair's Submit fails, the same page offers Send to the developer and Support report beside trying again, and the report lists what failed.

To receive pre-release updates, [open Panel Assistant in Marketplace or HACS](https://my.home-assistant.io/redirect/hacs_repository/?owner=panel-assistant&repository=ha-integration) and enable pre-releases for the repository.

## 1.0.10 - 2026-12-16

Panel Assistant 1.0.10 fixes problems owners reported with 1.0.9, most importantly setup on rooted panels, and includes the 1.0.10 Android app.

- **Setup finishes on more rooted panels.** Setup no longer stops when the panel's root helper refuses to take over the setup connection. This covers the Lenovo ThinkSmart View, Android 11 panels such as the NSPanel Pro Gen2, and Android 15 to 17 devices. Trying setup again no longer fails because a helper from an earlier attempt is still running, and panels left in that state by 1.0.9 don't need a reboot.
- **Updates replace an older recovery helper.** On a rooted panel, an app update no longer leaves an earlier helper running in its place, which made setup report "the recovery helper exited at once".
- **Update Repairs that make sense.** An update Repair names the panel, shows the current retry hold and what closing it does, and goes away once the panel can be updated again.
- **The microphone Repair clears as soon as the panel reports voice.**
- **Shelly Wall Display setup says what stopped.** If the display step fails, Panel Assistant names the step that stopped and why.

[Full release notes](https://panel-assistant.io/go/release-notes?v=1.0.10)

## 1.0.9 - 2026-12-14

Panel Assistant 1.0.9 fixes problems owners reported with 1.0.8, mostly on rooted panels, and includes the 1.0.9 Android app.

- **Setup finishes on more rooted panels.** A panel whose root access refuses Android's debug shell, or that is rooted with Magisk, no longer stops setup with an unclear root reading or "ADB recovery unavailable".
- **Fewer Repairs that don't apply.** A panel that is connected and managed by Panel Assistant no longer gets "address changed" or "cannot be updated" Repairs.
- **Zigbee pairing works on stock NSPanel Pro 4.x firmware.** Request join now reaches the panel's Zigbee gateway and shows its answer.
- **The entity list works even when Home Assistant's own list fails.** One entity that breaks Home Assistant's state list no longer stops the entity filter.

[Full release notes](https://panel-assistant.io/go/release-notes?v=1.0.9)

## 1.0.8 - 2026-12-11

Panel Assistant 1.0.8 handles a failed panel update with a single Repair, finishes setup on more panels and brings the panel app's 1.0.8 fixes.

- **One Repair for a failed update.** When an update fails before its last step, a single Repair covers it. Try again and Clear error keep track of the build the panel still has to reach, and Finish setting up stays hidden until the failure is confirmed.
- **Setup finishes on panels that keep their own launcher.** When Android refuses to make the panel app the home screen, setup completes anyway and keeps a short notice instead of failing.
- **Unrooted userdebug tablets.** They now install as rootless panels.
- **Clearer setup reports.** The report says why the panel's local setup route was not used and names failures after it opened.
- **Translations.** The Shelly USB setup guide and the failed-update Repair are translated, and Dutch and Simplified Chinese text is corrected.

A big thank you to everyone who has started sending error reports with **Send to the developer**. It keeps long, verbose and potentially identifiable logs out of the forums, and it lets me find and fix problems even when you don't raise a GitHub issue. Reports are stored in Europe and are subject to GDPR deletion rules. They don't contain any personal identifiers, so the report ID is the only way I can match a report to you: if you think you might want a report deleted in the future, keep its report ID.

[Full release notes](https://panel-assistant.io/go/release-notes?v=1.0.8)

## 1.0.7 - 2026-12-03

Panel Assistant 1.0.7 lets every Repair that reports a failure send its report straight to the developer, and finishes setup in more cases.

- **Send a report from any failing Repair.** Repairs that report a failure, and each panel's Configure menu, offer Send to the developer and a copyable report with the panel's status at the top. Quote the reference it gives you on an issue, discussion or Discord post, or open a GitHub issue with it already filled in. Panels updated to 1.0.7 send their own reports through Panel Assistant too.
- **Setup finishes over network debugging.** When the panel's local setup route cannot open, the Finish setting up Repair completes over network debugging instead of waiting for an approval prompt that never appears (#38).
- **Android's own answer when device administrator setup fails.** The Repair shows what Android said instead of a general failure.
- **Removing a panel leaves nothing behind.** Its setup Repair and the tries it remembered go with it.
- **Download counts on the Marketplace.** Each release now carries the package the Home Assistant Marketplace counts.
- **Clearer messages in every language.** Setup, installer and Repair messages are corrected in all eleven languages.

[Full release notes](https://panel-assistant.io/go/release-notes?v=1.0.7)

## 1.0.6 - 2026-11-26

Panel Assistant 1.0.6 makes its Repairs say what to check when setup or an update stops, and makes moving a panel over from the Companion app work first time.

- **Repairs that say what to check.** When setup stalls or a panel refuses an app update, the Repair now says what to check, and retrying an update shows its progress (#38). A panel still on the old ha-paneld app gets steps that work.
- **Moving from the Companion app.** The panel keeps its identity, so it connects to Home Assistant, and setup carries on by itself once you finish the panel's own setup page.
- **Apps from your previous setup.** A new Repair lists them and links to the panel's Install page, where you can remove them.

[Full release notes](https://panel-assistant.io/go/release-notes?v=1.0.6)

## 1.0.5 - 2026-11-25

Panel Assistant 1.0.5 improves the Finish setting up Repair, keeps a panel's entities steady while it reconnects, and includes the 1.0.5 Android app with support for more panel hardware.

- **Finish setting up, or stop asking.** The Repair now offers Stop asking, and when the setup cannot finish it says which check stopped it (#38).
- **No flashes of unavailable.** A panel that reconnects within a minute keeps its entities available (#25).
- **More panel hardware.** The NSPanel Pro Gen2 has its own profile, so its two relays appear in Home Assistant, and the Electron SMT97T's two relays and the light strip on some Electron WF1589T panels are now supported. Thank you to @cyraxx, who worked out the Gen2 relay settings and tested them on their own panel (panel-assistant/android#215), and to @GrisuBerlin, who supplied the SMT97T and WF1589T details (#37, #42).
- **Wake word straight after a reply.** Saying the wake word again right after a reply now starts a new question. Thank you to @Ste05 for the report (panel-assistant/android#221).
- **Restarts no longer skip setup.** An update interrupted by a Home Assistant restart now leaves the Finish setting up Repair, so its last step can still run.

[Full release notes](https://panel-assistant.io/go/release-notes?v=1.0.5)

## 1.0.4 - 2026-11-14

Panel Assistant 1.0.4 has no user-facing features. It makes the changes asked for in the review of our submission to the HACS default list. Panels keep the 1.0.3 Android app.

[Full release notes](https://panel-assistant.io/go/release-notes?v=1.0.4)

## 1.0.3 - 2026-11-13

Panel Assistant 1.0.3 makes panels on a separate network, such as a VLAN or an IoT network, easier to add and keep working, and includes the 1.0.3 Android app.

- **Firewall problems explained.** When a panel and Home Assistant cannot reach each other, Panel Assistant says which address and port to allow.
- **Add a panel at any of its addresses.** IPv4, IPv6 or a name now all find the same panel, with one discovered card.
- **WebView updates without panel internet.** Home Assistant can fetch the update and hand it to the panel.
- **Your choices on the panel are kept.** Installs and updates no longer turn back on permissions or settings you changed on the panel.

[Full release notes](https://panel-assistant.io/go/release-notes?v=1.0.3)

## 1.0.2 - 2026-11-11

Panel Assistant 1.0.2 makes sure an install that never finished can no longer stop you adding your panel, and includes the 1.0.2 Android app, with fixes for proximity learning, screen wake and WebView updates.

- **Unfinished installs never block a panel.** Adding a panel that has an install still open now lets you carry on with it or cancel it and start again, and an install nobody is working on ends by itself.
- **One card per panel.** A panel heard at both an IPv4 and an IPv6 address now shows as one discovered card in most cases.
- **Network ADB survives a restart.** On a panel whose ADB runs as root, a network install that stopped early no longer leaves the panel out of reach after its next restart.
- **The WebView is offered again after a rollback.** A panel whose WebView went back to an older version is offered the WebView update again, and the 1.0.2 Android app stops restarting itself in that state.

[Full release notes](https://panel-assistant.io/go/release-notes?v=1.0.2)

## 1.0.1 - 2026-11-10

Panel Assistant 1.0.1 makes updates more dependable and includes the 1.0.1 Android app, which learns its proximity sensor from your touches, so setting up proximity is now optional.

- **WebView updates finish.** Updates started in Home Assistant now install the panel's WebView, where 1.0.0 left an unfinished Repair.
- **Presence learns from touches.** The 1.0.1 Android app learns its proximity sensor as you use it, so proximity setup is optional, and each panel's Presence select is in Home Assistant.
- **Steadier updates.** Slow copies get time to finish, a stalled one says why, and a panel's update shows what changed in the Android app.
- **Clearer status.** A panel that never finished signing in says so, and short-lived Repairs no longer pop up and vanish.

[Full release notes](https://panel-assistant.io/go/release-notes?v=1.0.1)

## 1.0.0 - 2026-11-06

Panel Assistant 1.0 is here. Your panels and Home Assistant now share one fast, dependable connection for everything, so updates, voice, settings and the sidebar all just work, even for a panel on another part of your network.

- **Hands-free updates.** Panel updates now bring a compatible WebView with them, and reach panels Panel Assistant cannot address directly.
- **Talk to your panels.** Say "show the kitchen page", set timers that keep ringing until you say "stop", and the room's speakers go quiet while you talk.
- **Control from automations.** Buttons to bring a panel back to its dashboard, plus theme, idle return and screen timeout you can change from an automation.
- **Set up in one go.** A new panel finishes its own setup, picks the right display size and joins Home Assistant on its own; a reinstalled panel keeps its entities and history.

Before you install: Panel Assistant 1.0 needs an installation that has already run 0.9.0, and make a Home Assistant backup first.

[Full release notes](https://panel-assistant.io/go/release-notes?v=1.0.0)

## 0.9.0 - 2026-10-08

A small release that finishes moving the last internal names onto the project's own namespace before 1.0, plus a few things that were ready. Install it before your panels take ha-paneld v0.9.11.

Pairs with ha-paneld v0.9.11.

### Update Panel Assistant first

**Update Panel Assistant to 0.9.0 before your panels take ha-paneld v0.9.11.** Only this release reads v0.9.11's release files. Panels on an older Panel Assistant simply stay on v0.9.10 until you update.

### New

- **Announcements play in step.** An announcement sent to several panels now plays on all of them together instead of echoing from room to room. Needs ha-paneld v0.9.11.
- **Panels still on MQTT move by themselves.** Panel Assistant moves them to its own connection, keeping entity IDs, history and customisations. MQTT support ends after this release line.
- **Czech and Brazilian Portuguese.**

### Changed

- **The last internal names moved to the project's own namespace.** Panel Assistant reads both old and new names, so every earlier ha-paneld release still installs.

## 0.8.0 - 2026-10-07

Panel Assistant 0.8.0 goes looking for your panels instead of waiting for you to add them. Panels that Home Assistant already knows through the Companion app, Fully Kiosk, ESPHome or a Shelly Wall Display now show up under Discovered, and Panel Assistant looks for them as soon as Home Assistant starts. Voice grows up a bit too: timers work, and when a panel's microphone can't hear anything, a Repair tells you so instead of the voice assistant quietly not answering. The sidebar and both USB installers now speak German, Spanish, French, Italian and Simplified Chinese. This release is also the one that installs ha-paneld v0.9.10, so please update Panel Assistant before your panels.

Pairs with ha-paneld v0.9.10.

### Update Panel Assistant first

**Update Panel Assistant before your panels take ha-paneld v0.9.10.** v0.9.10 moves the app's code to its new name, and only this Panel Assistant release knows how to install it, start it and grant its permissions. Panels connected to an older Panel Assistant aren't offered v0.9.10: they stay on the build they have and keep working, and they get the update once you install this release.

### New

- **Panels Home Assistant already knows show up under Discovered.** If a panel runs the Home Assistant Companion app or Fully Kiosk, or reaches Home Assistant through ESPHome or a Shelly Wall Display, Panel Assistant finds it on its own and lists it under **Settings, Devices & services, Discovered**, even before you've added a panel. Choose **Add** to install Panel Assistant's app on it; the old app and its device stay as they are. **Ignore** keeps it out of the list for good. A phone running the Companion app is not offered unless it has network debugging turned on. A Companion panel is found only while its Wi-Fi IP address sensor is enabled, and discovery relies on Home Assistant's standard DHCP discovery. A device that turns out not to be a panel is checked again at most once an hour.
- **Looks for known panels at start-up.** Installing or updating Panel Assistant restarts Home Assistant, so the search for panels other integrations know now runs as soon as Home Assistant has started, and again whenever you open **Add integration** for Panel Assistant, while you're there to see the result.
- **Voice timers.** Say "set a timer for one minute" to a panel whose voice assistant is on, and the panel rings when the time is up, then says the timer's name if you gave it one. Cancelling, pausing, adding time and asking how long is left work too. Home Assistant keeps the timers, as it does for a Voice Preview Edition; the panel only rings.
- **A Repair that says why voice isn't listening.** A panel whose microphone hasn't been proven to work checks it before listening. If the check hears only silence or gets no audio, Home Assistant shows a Repair naming the panel and what the check found, instead of the voice assistant quietly not answering. Turning the voice assistant off and on again in the panel's settings checks it again, and the Repair clears once the panel reports anything else.
- **The sidebar and installers in five languages.** The Panel Assistant sidebar and both USB installation routes, including consent, progress, refusals and recovery, are translated into German, Spanish, French, Italian and Simplified Chinese, along with the remaining entity names and error messages. Changing language keeps where you were.
- **Dutch, Polish and Ukrainian are complete.** The sidebar, installers, Repairs and entity names are now fully translated in these three languages.
- **Remove ha-paneld from a panel.** A new option in the panel's settings in Home Assistant hands the home screen back to the panel's own launcher and removes the app, after showing what removal means for your panel model and firmware. If it can't hand the home screen back safely, it stops with nothing removed and says why.
- **Panels with network debugging on show up under Discovered too.** A device on your network that announces Android network debugging is offered under **Settings, Devices & services, Discovered**, so you can add it without typing its address. A panel another integration already knows still shows as one card, and **Ignore** keeps it hidden even if its address changes.
- **A fuller device card.** A panel's device card in Home Assistant shows its vendor firmware and Android release on the Hardware line, for example `1.11.0 · Android 8.1.0`, and its serial number: the panel's own hardware serial where the app can read it, otherwise its Android ID. The product name and app build still lead the card. Panels need ha-paneld v0.9.10 for this; on older builds the card stays as it was.

### Changed

- **Installs and updates ha-paneld v0.9.10.** The app's code moved to its new name, `io.panelassistant.android`, and Panel Assistant now takes the names it uses to start the app and grant its permissions from the signed release itself. An install started by 0.7.0 still resumes unchanged.

### Fixed

- **Permissions are put back after an update, even when the panel is slow to answer.** After an update over the network, the restarting panel can stop answering for a while. Panel Assistant used to try once and give up without a word; it now keeps trying for up to three minutes in the background, and leaves the panel alone if it changed or was removed meanwhile.
- **Camera and microphone permissions are granted on Android 8.1 panels.** Panel Assistant asked Android 8.1 for its hardware features in a way that version doesn't understand, so these two permissions were never granted there.
- **Updating a panel straight after adding it works.** The check for an old app left on the panel no longer blocks an update while it looks, and a real update or move in progress still refuses a second one.
- **One build Panel Assistant can't use no longer hides the rest.** If the update list contained a signed build this release can't install, every other build disappeared with it. Panel Assistant now skips just that one.
- **A first install of the recommended build is no longer refused.** Panel Assistant offered its recommended build and then refused to install it unless you picked it by hand.
- **Permission checks work on Android 14 panels.** Panel Assistant now reads Android 14's answers when it checks a panel's permissions, instead of treating them as a failure.
- **Slow panels finish installing.** Panel Assistant now gives a panel up to 30 seconds to answer each check during an install, instead of 5.
- **Panels that still have the old MQTT update buttons finish moving to Panel Assistant's connection.** Those retired buttons no longer hold up the move or keep its Repair open.
- **Translation corrections** in Repair instructions, discovery text and pre-release wording.
- **The old accessibility entry is cleaned up after the move.** When Panel Assistant switches a panel's accessibility service to the app's new name, it now removes the old name instead of leaving it listed beside the new one.

## 0.7.0 - 2026-10-04

Panel Assistant 0.7.0 takes over the jobs panels used to do for themselves. It is the last Panel Assistant release that supports MQTT panels and the last that moves them over to its own connection, so if your panels still use MQTT, please move them now. It also moves panels to the new app from Home Assistant with one click. Sorry, Sonoff NSPanel Pro owners: before this, each panel had to hand itself over, which needed a root helper that some NSPanel Pros have no room for. If yours got stuck, or 0.6.3 told you "The release did not match its signature, so nothing was installed", that was my approach, not your panel, and you should never need Magisk or to delete anything from the system partition.

Pairs with ha-paneld v0.9.9.

### Moving off MQTT

**Move your panels now.** Each panel that has used MQTT gets a Repair that moves it to Panel Assistant's own connection; panels that never used MQTT never see it. You can also choose **Configure** on the panel and set **Control** to **Panel Assistant**. No YAML is needed. MQTT still works in this release, but future feature releases build on Panel Assistant's connection, so MQTT set-ups will not get new features after this.

### Moving from the old app

**The panel app has a new Android app id, `io.panelassistant.android`.** A panel still running the old ha-paneld app, including one whose earlier move was refused or stopped partway, gets a "Move to the new app" Repair under **Settings, Repairs**. One click backs the panel up into Home Assistant, installs the new app over your network and carries its settings, device and entities across. You don't need to root the panel or type any commands. If the panel asks whether to allow USB debugging, tap Allow. Once the new app is clearly running the panel, Panel Assistant removes the old app automatically, and if it can't, a Repair says why. Updating a panel that still runs the old app points you to this Repair instead of starting a move of its own.

**Move before v1.0.** Moving panels to the new app is supported through the 0.x releases only. v1.0 will not move panels, so please move yours before then.

### New

- **Voice assistant preview.** A panel that offers voice appears as an Assist satellite on its own device, with a listening colour for each pipeline. It is an early preview and may change.
- **Panel cameras and speakers as native entities.** A panel with a camera appears as a camera, and its speaker as a media player with its volume, ready for announcements. No MQTT involved.
- **Panels hear about Home Assistant restarts.** Panel Assistant tells each panel when Home Assistant is shutting down and when it is ready again, and, once it has timed a restart, how long one usually takes on your system. While a panel itself restarts, its status and the sidebar say so.
- **Repairs that tell you what needs doing.** You get one when Home Assistant needs a restart to load a newer Panel Assistant, when a panel is missing an Android permission it needs, and when a panel can no longer be updated at all, which used to go unnoticed because the panel still looked healthy. Installer failures show up in Repairs too, with support reports laid out for people to read.
- **Pick a known panel when adding one.** The add-panel flow offers panels it already knows about.
- **Builds on the device card.** You can see which build each panel and the integration are running.

### Improved

- **Panel updates are easier to follow.** The update dialog shows one steady step line, and an update is only marked done once the restarted panel is back on its dashboard. A retried update finishes when the panel has already updated.
- **Panels follow Panel Assistant's update channel.** A panel is offered only builds that match the channel Panel Assistant is on, and pre-releases only when that panel's pre-release switch is on.
- **Network installs match USB installs.** A panel installed over the network gets the same Android permissions as one installed over USB, so touch sounds and similar controls work straight away. Panel Assistant also puts back any permission Android shows as missing, and if a panel refuses one, the log says so and the install still finishes.
- **The sidebar works on a phone**, with Home Assistant's menu button and an overflow menu, and panel settings open there too.
- **Panels that move address are followed**, verified at the new address and kept with their device and entities.
- **Network debugging asks first.** Approving an update over ADB is easier to find and names the panel, a new key is only offered to the panel when you ask, background checks never pop up an approval prompt, and Panel Assistant rechecks what you agreed to just before it installs.

### Fixed

- **No more false or stuck update Repairs.** A failed update Repair retries the current release and clears once the panel is on the right build, and a panel is never asked to update to the version it already runs.
- **Installs only complete once the panel is confirmed as the home screen**, and your existing setup is kept.
- **A panel that already moved itself to the new app is adopted** instead of getting a misleading Repair about its address, and an adoption interrupted by a restart finishes at start-up.
- **Adding a panel whose old app is not answering no longer installs the new app beside it.** Home Assistant asks you to open the old app or restart the panel first.
- **No alarming messages while a panel is getting ready**, and USB-installed panels skip asking where Home Assistant is.
- **Panels no longer show a "null" area.**
- **Media permission Repairs only appear when you use a feature that needs them.**
- **Translation corrections** from a review of every language.

## 0.7.0-rc5 - 2026-10-04

Pairs with ha-paneld v0.9.9-rc5.

### New

- **Each panel's speaker shows up as a media player**, with its volume, ready for announcements.
- **Panel Assistant removes the old app when it is left beside the new one.** Once the new app is clearly running the panel, Panel Assistant backs the panel up and uninstalls the old app with nothing for you to click. If it can't, a Repair says why: network debugging is off or refused, or it couldn't confirm the new app is the one in charge.

### Fixed

- **Moving a panel to the new app takes one run.** Before, the move restored the panel's settings twice and the second restore could fail, so the Repair said the move had not finished and had to be run again.
- **A panel that already moved itself to the new app is adopted** instead of getting a misleading Repair about its address.
- **Background checks never ask the panel to trust Home Assistant's debugging key.** An adoption interrupted by a restart now finishes at start-up.
- **The restart Repair appears promptly after an update is installed.**
- **Media permission Repairs only appear when you use a feature that needs them.**
- **A failed update-route check waits before trying again** instead of retrying in a tight loop.

## 0.7.0-rc4 - 2026-10-03

Pairs with ha-paneld v0.9.9-rc4.

### New

- **A Repair when a panel can no longer be updated.** A panel gets app updates either by installing them itself or through Home Assistant over network debugging. A panel that loses both still looks perfectly healthy, so until now nobody noticed it had stopped updating. Panel Assistant now raises a Repair that explains what happened and links to the fix. It does not raise one for a dropped connection or a panel that is just restarting.

### Improved

- **Panels follow Panel Assistant's update channel.** A panel is offered only builds that match the channel Panel Assistant itself is on and that it can talk to, and pre-releases only when that panel has its pre-release switch on. The newest eligible build wins across all release sources.
- **Panel settings open in the Home Assistant sidebar.**

### Fixed

- **The move Repair finishes panels caught halfway.** That covers three cases:
  - a panel whose new app only ever waited beside the old one;
  - a move that was accepted but not completed;
  - a move whose identity reached Home Assistant only partly.

  If the new app's records can't be read, the Repair now treats them as unknown rather than empty.
- **Adding a panel whose old app is not answering no longer installs the new app beside it.** Home Assistant asks you to open the old app or restart the panel first.
- **A retried update finishes when the panel has already updated** instead of waiting forever.
- **Network debugging asks before it offers a new key to the panel.** Passive checks no longer pop up an approval prompt on the panel.
- **Updates and the move Repair recheck what you agreed to just before installing**, so a setting you changed in the meantime is respected.

## 0.7.0-rc3 - 2026-10-02

**Sorry, Sonoff NSPanel Pro owners.** The move to the app's new name was first built the way ha-paneld did everything in its MQTT-only days: entirely on the panel. The panel had to hand itself over to the new app, and that needed the root helper, which since version 0.9.4 has to be registered in the panel's system partition. On some NSPanel Pros that partition is full, so the helper could not go in, even though the app on these panels can use root by itself and doesn't need the helper to run. If your panel got stuck partway through the move, refused to install, or Panel Assistant 0.6.3 told you "The release did not match its signature, so nothing was installed", that was down to this approach, not your panel. Please don't install Magisk or delete anything from the system partition to get round it; you should never need to.

The fix plays to what Panel Assistant is there for. Instead of asking each panel to move itself, Panel Assistant 0.7.0-rc3 does the heavy lifting from Home Assistant: it shows a Repair for each panel that still needs to move, and one click backs the panel up, moves it to the new app over your network and keeps its settings. If the panel asks whether to allow USB debugging, tap Allow. Having one central Panel Assistant looking after the panels has already made this move far simpler, and it is how future moves will be done. One case isn't handled yet: if the new app has already run beside the old app, for example after an earlier attempt, the Repair says so and changes nothing; a later release will cover it. The ha-paneld 0.9.9-rc3 installer also stops failing on these panels: when there is nowhere to put the helper, it warns and finishes without it. Thank you to everyone who reported this and sent logs.

Pairs with ha-paneld v0.9.9-rc3.

### New

- **Move a panel to the new app from Home Assistant.** A panel still running the old ha-paneld app, including one whose move to the new app was refused or stopped partway, gets a Repair called "Move (panel name) to the new app". One click backs the panel up into Home Assistant, installs the new app over your network, carries its settings across and removes the old app. You don't need to root the panel or type any commands. If the panel asks whether to allow USB debugging, tap Allow. If the new app has already run beside the old app, the Repair says so and changes nothing for now.
- **A Repair when a panel is missing an Android permission.** When Panel Assistant installs or updates the app on a panel it is allowed to reach over network debugging, it puts back any permission the app needs that Android shows as missing, and leaves the rest alone. If the panel still reports a missing permission, a Repair shows the steps to take on the panel.
- **Panels hear about Home Assistant restarts.** Panel Assistant tells each panel when Home Assistant is shutting down and when it is ready again, and, once it has timed a restart, how long one usually takes on your system.

### Improved

- **Updates no longer start a panel's own move.** Updating a panel that still runs the old app now points you to its Repair instead, so the two cannot get in each other's way.

### Fixed

- **Translations.** Corrections from the quarterly review of the translated text in every language.

## 0.7.0-rc2 - 2026-10-01

The second release candidate for Panel Assistant 0.7.0 brings smoother panel updates, helpful Repairs and a native camera. Reminder: 0.7.0 is the last Panel Assistant release that supports MQTT panels and the last that moves them over to its own connection. Pairs with ha-paneld v0.9.9-rc2.

### New

- **Panel cameras as native camera entities.** A panel with a camera now appears in Home Assistant as a camera, with no MQTT involved.
- **A Repair to move off MQTT.** Each panel that has used MQTT gets a Repairs item that moves it to Panel Assistant's own connection. Panels that never used MQTT never see it.
- **A Repair when Home Assistant needs a restart.** After you install a newer Panel Assistant, Repairs tells you a restart is needed to load it.

### Improved

- **Panel updates are easier to follow.** The update dialog shows one steady step line, moves at a pace that matches what the panel is doing, and finishes only once the panel is showing its dashboard again.
- **An update stays offered until the panel is back.** The update is only marked done once the restarted panel has proven it is running.
- **Network installs match USB installs.** A panel installed over the network gets the same Android permissions as one installed over USB, so touch sounds and similar controls work straight away. If a panel refuses one, the log says so and the install still finishes.
- **The sidebar works on a phone.** The Panel Assistant header now has Home Assistant's menu button and an overflow menu, stays on one row, and shows a dot only for notifications that are really there.

### Fixed

- **No more false update Repairs.** Panel Assistant no longer asks a panel to update to a version it already runs, such as the stray "update to 0.9.8-rc1" Repair.
- **New panels finish setup without MQTT.** Panels added on a system without MQTT no longer get stuck partway through setup.
- **No alarming messages while a panel is getting ready.** A panel that cannot hand over to Panel Assistant yet now waits quietly instead of showing an error.
- **USB-installed panels know Home Assistant set them up.** These panels now skip asking where Home Assistant is.

## 0.7.0-rc1 - 2026-09-30

This release pairs with ha-paneld v0.9.9-rc1, the last panel release that supports MQTT and the last one that can move an older MQTT panel over to Panel Assistant's own connection. If your panels still use MQTT, please move them now. Future feature releases will build on Panel Assistant and its connection, so MQTT set-ups will not get new features after this. MQTT still works in this release.

**Trying this release candidate through HACS:** open **Settings, Devices & services, HACS**, then the **Panel Assistant** device. Its **Pre-release** switch is under **Diagnostic** and disabled by default: enable it, turn it on, and HACS offers release candidates as updates.

### Moving off MQTT

- **Move your panels now.** Update each panel to ha-paneld v0.9.9-rc1, add it to Panel Assistant, then choose **Configure** on the panel and set **Control** to **Panel Assistant**. No YAML is needed.

### New

- **Update panels that have no internet access.** Home Assistant now downloads and checks the signed release itself and hands it to the panel over your local network.
- **Restart notices.** While a panel restarts, its status and the sidebar say so for a short time instead of it just going quiet.
- **Pick a known panel when adding one.** The add-panel flow now offers panels it already knows about.
- **Readable support reports.** Installer reports are laid out for people to read, and installer failures show up in Repairs.
- **Builds on the device card.** You can see which build each panel and the integration are running.
- **Voice assistant preview.** A panel that offers voice appears as an Assist satellite on its own device, with a listening colour per pipeline. This is an early preview that may change.

### Improved

- **Hands-free identity upgrade.** Panels moving to the new app identity finish the handover on their own, even without internet access, and keep their device and entities.
- **Panels that move address are followed.** A moved panel is verified at its new address and keeps its device and entities.
- **IPv6-only panels can be added.** Panels found over IPv6 alone are now offered.
- **Clearer ADB update approval.** Approving an update over ADB is easier to find, names the panel and clears itself once done.

### Fixed

- **Update repairs clear themselves.** A failed update repair retries the current release and disappears once the panel is on the right build.
- **Panels no longer show a "null" area.** Panels stuck with a literal null area are repaired.
- **Installs are more reliable.** An install only completes once the panel is confirmed as the home screen, and your existing setup is kept.
- A panel installed over the network gets the same Android permissions as one installed over USB: changing system settings, showing over other apps and its accessibility service. Touch sounds and other controls that need them no longer stay unavailable after a network install. If the panel refuses any of them, the Home Assistant log reports it and the install still finishes.

## 0.6.3 - 2026-09-27

### Fixed

- **New panels talk to Home Assistant directly.** A panel added to a Home Assistant without MQTT came up with almost nothing, because it still started with MQTT in charge. Panels you add now use Panel Assistant's own connection from the start, and their sensors and controls appear straight away.
- **Switching a panel off MQTT no longer needs YAML.** Choose **Configure** on the panel and set **Control** to **Panel Assistant**. The `native_entities` line in `configuration.yaml` is no longer needed; if you set it, `true` or `false` still decides for every panel.

Panels you added before this release keep their current setting.

## 0.6.2 - 2026-09-27

### Fixed

- **You can add a new panel again.** Choosing the recommended ha-paneld version left the field looking empty, and Home Assistant refused to continue with "Not all required fields are filled in". Once ha-paneld 0.9.8 replaced its test versions, that left no way to install on a new panel from the setup screen. The recommended version now fills in and the form moves on.

## 0.6.1 - 2026-09-26

### New

- **Offline panels can move to the new app.** A panel that can't reach the internet can now move to ha-paneld's new app: Home Assistant downloads and checks the new app and hands it to the panel over your local network, the same way it already delivers updates. Needs ha-paneld 0.9.8-rc2 or later.

### Improved

- **An unfinished move stays visible.** A panel that hasn't finished moving to the new app shows as a pending update, so you can see it and try again.
- **Retrying a move picks up where it left off**, reusing the new app if it's already on the panel.
- **Updates match the app each panel runs**, old or new, and a panel partway through the move is only offered releases that are genuinely newer.

### Fixed

- **Safety wording in Dutch, Polish and Ukrainian** is corrected throughout setup, approval and recovery text.

## 0.6.0 - 2026-09-26

This one has been a long time coming, and we're really pleased with where it has landed. Panel Assistant 0.6.0 is the first release that can run your panels without MQTT: each panel talks to Home Assistant over its own connection, and Panel Assistant looks after its entities directly. MQTT keeps working exactly as before, and nothing changes until you choose to switch a panel over.

### Moving a panel off MQTT

**How it works.** Your panel already keeps its own signed-in connection to Home Assistant. Once you switch it over, its sensors, controls and commands travel over that connection instead of through your MQTT broker. Panel Assistant takes over the panel's existing entities with their entity IDs, history and customisations intact, so your dashboards and automations carry on as they were. The panel then stops announcing itself over MQTT.

**What you need to do.**

1. Update the panel to ha-paneld 0.9.8 or later.
2. Add `native_entities: true` under `panel_assistant:` in `configuration.yaml` and restart Home Assistant. This makes the choice available; on its own it changes nothing.
3. In Settings, Devices & services, Panel Assistant, choose **Configure** on the panel and set **Control** to **Panel Assistant**. We'd suggest trying one panel first.

**Why switch.** One less moving part between your panels and Home Assistant, and it's where Panel Assistant is heading. Commands still follow the same approval rules, and anything sensitive still needs approval on the panel's own screen.

**What to watch for.** Each of these shows up in Repairs with the fix spelled out:

- An MQTT entity you've customised (a name, icon, area, label or alias of your own) that has no native equivalent keeps the panel's MQTT entities in place until you delete it or clear those settings.
- A panel still on an older ha-paneld keeps announcing over MQTT. Panel Assistant disables the duplicates until you update it.
- If Home Assistant has merged two panels' MQTT devices, the switch is refused until they're separated.

**Changing your mind.** Set **Control** back to **MQTT** and the entities move back. If you'd like to look before you leap, **MQTT, with native reports for comparison** keeps MQTT in charge while the panel reports over both.

### New

- **Updates for panels without internet access.** Home Assistant downloads and verifies each ha-paneld release, then sends it to the panel over your local network. Panels that can't accept an uploaded app (older than 0.8.6, or with APK upload turned off) still download it themselves. Home Assistant needs to reach GitHub for this.
- **A clearer device page.** It shows the panel's real model, such as Shelly Wall Display X2i, the app version with its build, and a new sensor showing which Panel Assistant build the panel is connected through.
- **Dutch, Polish and Ukrainian.** Setup, repair and error text is machine translated and checked against the English, which stays authoritative.
- **IPv6-only networks.** Home Assistant now discovers panels that have only IPv6 addresses.
- **Better diagnostics.** A panel's diagnostics download now names the database operation that failed.

### Improved

- **Panels stay online when their address changes.** A panel connected to Home Assistant is never shown as unavailable. If its stored address stops answering, Home Assistant confirms it's the same panel and switches to the address it's connecting from, and the Status sensor reads "Connected, address unreachable" until then. Re-adding a moved panel updates it instead of creating a duplicate.
- **New panels finish setup in one go.** When you add a panel that has already signed in, you confirm its account right there in the add flow, instead of finding a repair later.
- **No notification prompt on new panels.** Both installers grant the app's notification permission before its first start on Android 13 and later.
- **More forgiving installs.** Installing the version a panel already runs just finishes. Picking a different version after an interrupted attempt carries on with your new choice. The USB installer tidies up its copy of the app once the install works, and no longer stops with a false "couldn't save its progress" error.
- **Tidier native entities.** With a matching ha-paneld release, a panel can say which sensors it doesn't have, and their entities are removed instead of sitting unavailable.

### Fixed

- Panels whose MQTT devices Home Assistant had merged can no longer disable or delete each other's entities.
- Panel Assistant is ready for ha-paneld's new app id: releases under either id install from Home Assistant, the USB installer and the manual file route, and a panel isn't marked as moved to the new app until the new app answers.
- A successful tap on the panel screenshot in the sidebar is no longer reported as refused.
- Choosing a third version in the browser installer is no longer refused as busy.
- Files copied over USB carry the right date instead of 1970.
- Panels running development builds can be read.

## 0.5.0 - 2026-09-19

### New

- **Ready for ha-paneld's new app id.** Panel Assistant installs and checks releases under either the old or the new id, and prefers the new one when a release offers both. Install this before the ha-paneld release that changes the id; older Panel Assistant versions refuse it.
- **Smooth move to the new app.** A panel running the old app is no longer refused. The new app installs beside it, then the panel moves its own settings across and removes the old app by itself. The install waits for that to finish, and if it's still going when Panel Assistant stops watching, a repair lets you check again later.
- **No more typing Home Assistant's address into a panel.** When Panel Assistant installs or adopts a panel, it tells the panel where Home Assistant is. The panel checks the address works from its own network first, and only a local address is ever passed on. Needs a matching ha-paneld release.

### Improved

- The panel's settings backup is verified before an update replaces the app, and a record of it is kept alongside. An unreadable backup stops the update.
- Release lookups follow ha-paneld to its new repository address.

## 0.4.1 - 2026-09-16

### Fixed

- The sidebar's panel picker no longer logs a deprecation warning when it looks up a panel's name.

## 0.4.0 - 2026-09-16

### New

- **Fewer approval prompts from the sidebar.** When a panel offers it, Home Assistant gives the sidebar a signing key, and signed requests for lower-impact settings, such as display and power, no longer need approval on the panel. Everything else still does. Hardened mode requires physical access to the panel. High-impact remote actions cannot proceed until someone approves them on the panel's screen; they cannot be approved remotely. Needs a matching ha-paneld release.
- **A device page button in the sidebar** that opens the selected panel's own device page.

### Improved

- The sidebar's top bar has proper icon buttons matching Home Assistant's own header: GitHub, add a panel, integration settings and the new device page.
- The panel picker shows each panel's real name instead of its raw identifier.
- The picker keeps its contrast in dark mode, and opening a panel shows a spinner.

## 0.3.1 - 2026-09-16

### Improved

- HACS now shows the Panel Assistant icon and the same introduction as panel-assistant.io, with one-click buttons to open it in HACS and start setup. No code changes.

## 0.3.0 - 2026-09-14

### New

- **Your panel's own interface in the sidebar.** Pick a panel from the top menu and you get its full web interface, with the same dashboard, settings and logs as its `:8888` page. Adding a panel and the integration's settings are in the same bar.
- **Native connection, for testing.** Setting `native_entities: true` under `panel_assistant:` in `configuration.yaml` lets a panel report and take commands over its own connection instead of MQTT, chosen per panel in the integration's options. Off by default; MQTT is unaffected.

### Improved

- The sidebar shows the installed Panel Assistant version and build, so you no longer need a diagnostics download to check it.

### Fixed

- Renaming a panel, retrying a failed handover or losing power partway through no longer leaves stray or duplicate entities.

## 0.2.1 - 2026-09-13

The first full release, so HACS offers it without turning on beta versions.

### Improved

- The version list only offers ha-paneld releases with a signed install description. Until the next stable ha-paneld ships one, that means release candidates, marked as test versions.

### Fixed

- The sidebar's Install link opens the installer again.

## 0.2.0b1 - 2026-09-12

### New

- **A new name.** The integration is now Panel Assistant, with proper version numbers. Earlier installs won't be offered this as an update, so follow "Updating from 0.1.x" in the README.
- **Install over USB.** Plug the panel into the computer you're browsing on and press Install once. The installer copies, installs and starts the app, grants what it needs and hands over to the panel's own setup, with plain progress and technical detail tucked behind "Details for support". Home Assistant doesn't need a TLS certificate for this.
- **Choose your version,** with the newest stable release picked for you and release candidates marked for testing.
- **One way to add a panel.** Start with its address and Home Assistant works out whether to connect it, offer an install, or explain what's missing. A panel already running ha-paneld offers to open its setup if that isn't finished.
- **Helpful errors** when a panel can't be reached, with per-model help on panel-assistant.io.
- **Device details** for each panel: manufacturer, model, Android version and area.
- **Internal build feed,** optional, set with `build_feed` under `panel_assistant:` in `configuration.yaml`.

### Improved

- Reinstalling the version a panel already runs finishes its setup instead of stopping with an error.
- The panel isn't offered the same update twice once Home Assistant shows it.
- The Home Assistant pages and the installer match the panel's own setup wizard.

### Fixed

- USB installs work on panels whose debug bridge refused the app's port, wait for the app to start before checking it, and set the right file permissions. The installer never tells you to unplug a panel powered by that cable.

## 0.1.0 - Unreleased

### New

- **Add a panel** by hostname or IP address, checked through its health endpoint, with one device, a status sensor and downloadable diagnostics.
- **Install over the network.** Home Assistant checks the panel and the signed release, installs and starts the app, and adds the panel only once it answers as expected. Panels that need debug approval ask for it once on screen.
- **Try a release candidate** while keeping the latest stable release as the default.

### Improved

- An install carries on if its dialog closes, resumes safely after a reload, and never repeats a step whose outcome is unclear.
- Existing installs are never upgraded or overwritten by this release.
