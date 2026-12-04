// src/stale-module.mjs
var e = ["panel-assistant-sidebar", "panel-assistant-usb-install"], t = "panel-assistant-module-reloaded";
if (e.some((e) => customElements.get(e))) {
	let e = null;
	try {
		e = sessionStorage.getItem(t), sessionStorage.setItem(t, import.meta.url);
	} catch {
		e = import.meta.url;
	}
	e !== import.meta.url && location.reload();
}
// src/translations/index.mjs
var n = Object.freeze({
	en: {
		sidebar: {
			reportOpen: "Send to the developer",
			reportDisclosure: "Sending shares panel details and any available recent panel warnings with the developer through a private support service.",
			reportPreview: "Report preview",
			reportCopy: "Copy report",
			reportReference: "Report reference",
			reportCopyReference: "Copy reference",
			reportClose: "Close",
			reportSend: "Send",
			reportLoading: "Preparing the report…",
			reportSending: "Sending the report…",
			reportSent: "Report sent.",
			reportRefresh: "The report is no longer available. Close and reopen this dialog to refresh it.",
			reportLoadFailed: "The report could not be prepared. Close and reopen this dialog to try again.",
			reportSendFailed: "The report could not be sent. Select Send to try again.",
			reportCopied: "Copied to the clipboard.",
			reportSelected: "The text is selected. Use your device’s copy command.",
			title: "Panel Assistant",
			versionLabel: "{version} build {build}",
			menu: "Open navigation",
			choosePanel: "Panel",
			more: "More options",
			addPanel: "Add panel",
			integrationSettings: "Integration settings",
			device: "This panel's Home Assistant device",
			showDevice: "Show device",
			github: "GitHub",
			unreachable: "unreachable",
			connectionDetails: "Connection details",
			connectionPoll: "Last successful health check: {time} ({age}).",
			connectionNoPoll: "No successful health check has been recorded.",
			connectionSessionUp: "The panel has a live session with Home Assistant.",
			connectionSessionDown: "The panel has no live session with Home Assistant.",
			connectionAttempt: "Home Assistant tried {address}: {outcome}.",
			connectionNoAttempt: "No direct health check has been recorded for the current address.",
			connectionSeconds: "{count} sec ago",
			connectionMinutes: "{count} min ago",
			connectionHours: "{count} h ago",
			connectionDays: "{count} d ago",
			connectionTimeout: "the health check timed out",
			connectionRefused: "the connection was refused",
			connectionTls: "the secure connection failed",
			connectionDns: "the address could not be resolved",
			connectionInvalid: "the health check received an invalid response",
			connectionIdentity: "the responding device did not match this panel",
			connectionFailed: "the health check failed",
			connectionAnswered: "the panel answered the health check",
			restarting: "Restarting ({reason})",
			restartingNext: "This panel will come back automatically. There is no need to refresh.",
			not_loaded: "not loaded",
			opening: "Opening {panel}…",
			loadingHint: "Just a moment",
			empty: "No panels are attached yet.",
			failed: "The panel could not be opened. It will be tried again shortly.",
			admin: "An administrator must open this page.",
			unreachableBody: "Home Assistant cannot reach this panel right now.",
			notLoadedBody: "This panel is not loaded in Home Assistant.",
			closed: "This panel was closed.",
			frameTitle: "Panel interface",
			picklesStory: "Pickles the panda has escaped and is causing havoc. He’s slow and stubborn, so getting him back may take a moment.",
			unreachableNext: "Check that the panel is powered on and connected to your network.",
			notLoadedNext: "Open Integration settings to check this panel’s connection.",
			failedNext: "Wait a moment while we try again, or choose another panel.",
			closedNext: "Choose another panel, or wait for this panel to reconnect.",
			pillOpening: "Opening",
			pillUnreachable: "Unreachable",
			pillNotLoaded: "Not loaded",
			pillRetrying: "Retrying",
			pillClosed: "Closed"
		},
		updateIndicator: {
			updateStatus: "Panel Assistant updates",
			updatePrereleaseOn: "Pre-release updates are on.",
			updatePrereleaseOff: "Pre-release updates are off.",
			updatePrereleaseDisabled: "In Disabled entities on the HACS device page, open Pre-release. In its settings, turn on Enabled and select Update. Then turn on Pre-release when it appears.",
			updatePrereleaseUnknown: "Pre-release status is unavailable.",
			updateOpenStore: "Open store settings",
			updateOpenHacsDevice: "Open HACS device",
			updateAvailable: "Panel Assistant {version} is available",
			updateInstalling: "Installing Panel Assistant {version}…",
			updateCurrent: "You have {version}.",
			updateNotes: "Release notes",
			updateInstall: "Install…",
			updateRestartTitle: "Restart Home Assistant to finish updating",
			updateRestartDetail: "{installed} is installed, but {loaded} keeps running until Home Assistant restarts.",
			updateRestart: "Restart…",
			updateRestartConfirm: "Restart Home Assistant now? It is unavailable while it restarts.",
			updateRestartNow: "Restart",
			updateCancel: "Cancel",
			updateRestartFailed: "Home Assistant did not restart: {error}"
		},
		haInstall: {
			title: "Install Panel Assistant on a panel",
			introduction: "Plug the panel into this computer with a USB cable. A new window will find it and install the app.",
			release: "Version",
			loading: "Loading versions…",
			catalogError: "The list of versions couldn’t be loaded.",
			empty: "No versions are available yet. Try again later.",
			choose: "Recommended version",
			otherVersions: "Choose another version",
			testing: "test version",
			devBuild: "dev build",
			retry: "Try again",
			start: "Continue",
			cancel: "Cancel",
			ready: "",
			unavailable: "The installer isn’t available. Update Panel Assistant, then try again.",
			admin: "Ask a Home Assistant administrator to install panels.",
			waiting: "Continue in the new window.",
			preparing: "Getting the app ready…",
			downloading: "Getting the app ready…",
			verifying: "Getting the app ready…",
			verified: "Continue in the new window.",
			installed: "Panel Assistant is installed. Finish setting up the panel in the window you opened for the install, then close this tab.",
			cancelled: "Cancelled.",
			popup_blocked: "Your browser blocked the new window. Allow pop-ups for this page, then press Continue.",
			invalid_request: "Choose a version first.",
			failed: "That didn’t work. Press Continue to try again."
		},
		installer: {
			title: "Set up your panel",
			preparing: "Getting the app ready…",
			preparingSlow: "Still getting the app ready. Keep the Home Assistant tab open.",
			connectHeading: "Connect your panel",
			connectBody: "Plug the panel into this computer with a USB cable, then press Find my panel.",
			usbDebugging: "USB debugging must be on in the panel’s developer options.",
			usbDebuggingHelp: "How to turn it on",
			connect: "Find my panel",
			allowHeading: "Allow this computer",
			allowBody: "On the panel, tick “Always allow from this computer” and tap Allow, so Panel Assistant can update it later without the cable.",
			checkingPanel: "Checking your panel…",
			confirmHeading: "Ready to install",
			confirmBody: "This installs the app and makes it your panel’s home screen. Panel Assistant does not remove or disable your other apps.",
			install: "Install",
			restartedDifferentVersion: "An earlier installation attempt used a different version. That attempt has been set aside.",
			alreadyInstalledHeading: "Already installed",
			alreadyInstalledBody: "This version is already on your panel. Continue to finish setting it up; nothing is copied or reinstalled.",
			continueSetup: "Continue",
			progressHeading: "Installing",
			stepCopying: "Copying the app to your panel…",
			stepFinishingCopy: "Finishing the copy…",
			stepInstalling: "Installing…",
			stepStarting: "Starting the app…",
			stepPermissions: "Giving the app what it needs to run…",
			stepOpening: "Opening your panel’s setup…",
			stepWebView: "Updating the panel’s browser engine…",
			stepWebViewUpdated: "The panel’s browser engine is up to date.",
			stepWebViewKept: "The panel’s browser engine was left as it is.",
			keepConnected: "Keep the cable plugged in until this finishes.",
			doneHeading: "Installed",
			doneOpening: "Taking you to your panel’s setup…",
			doneManual: "Finish setting up on the panel’s screen.",
			openSetup: "Open panel setup",
			errorHeading: "That didn’t work",
			tryAgain: "Try again",
			backToHa: "Back to Home Assistant",
			details: "Details for support",
			unsupported: "This browser can’t talk to USB devices. Open this page in Chrome or Edge on a computer.",
			handoffFailure: "The app couldn’t be fetched from Home Assistant. Go back to Home Assistant and start again.",
			noSelection: "No panel was chosen. Press Find my panel and pick it from the list, or try another cable: some cables power the panel but carry no data.",
			connectionTimeout: "The panel didn’t answer. Check the cable is firmly in, or swap it: a cable can power the panel and still carry no data.",
			disconnected: "The panel was disconnected. Plug it back in, wait for it to start, then press Try again.",
			cancelled: "Cancelled.",
			pageClosed: "The page was closed.",
			progress: "Progress",
			installProgress: "Installation progress",
			licenses: "Third-party licences",
			doneAnotherHomeAssistant: "This panel is signed in to another Home Assistant. Change Home Assistant and sign in on the panel to connect it here.",
			reconnectedHeading: "Panel Assistant can reach this panel again",
			reconnectedBody: "This panel already has the app, so nothing was installed. Home Assistant can now update it over your network."
		},
		errors: {
			installErrorGeneric: "Something went wrong. Keep the panel plugged in and press Try again.",
			installErrorUsbBusy: "Another app is using the USB connection. Close other apps using the panel’s USB connection, then press Try again.",
			installErrorBusy: "The panel is busy with another install. Wait a minute, then try again.",
			installErrorStorage: "This browser couldn’t save its progress. Allow this site to store data, then try again.",
			installErrorTarget: "A different panel was connected. Plug in the same panel and try again.",
			installErrorArtifact: "The app download couldn’t be checked. Go back to Home Assistant and start again.",
			installErrorNotClean: "This panel already has the app. Update it from Home Assistant instead.",
			installErrorIncompatible: "This panel can’t run this version of the app.",
			installErrorConnection: "The connection to the panel dropped. Keep it plugged in and press Try again.",
			installErrorHealth: "The app is installed but hasn’t started yet. Wait a moment, then try again.",
			installErrorPermissions: "The app is installed, but its permissions couldn’t be confirmed. Trying again is safe: keep the panel plugged in and press Try again."
		},
		journey: {
			version: "Version",
			connect: "Connect",
			install: "Install",
			setup: "Set up"
		},
		sidebarReason: {
			update: "update",
			settings: "settings",
			recovery: "recovery",
			reboot: "reboot"
		},
		support: {
			stopped: "Stopped",
			cause: "Cause",
			failedCheck: "Failed check",
			error: "Error",
			release: "Version",
			panel: "Panel",
			copied: "Copied",
			savedProgress: "Saved progress",
			earlierCopy: "Earlier copy",
			stagedCopy: "Staged copy",
			setAside: "Set aside",
			alreadyInstalled: "Already installed",
			permissions: "Permissions",
			setupAddress: "Setup address",
			setupHandover: "Setup handover",
			displaySizing: "Display and text size",
			networkAdb: "Network ADB",
			copiedDetail: "{bytes} bytes sent; waiting for the panel to confirm",
			none: "none",
			setupMissing: "not found; setup continues on the panel",
			webview: "WebView"
		},
		allPanels: {
			menu: "Menu",
			allPanels: "All panels",
			panelsGroup: "Panels",
			tabOverview: "Overview",
			tabSettings: "Settings",
			tabLogs: "Logs",
			logsCard: "Panel logs",
			logsCardHelp: "One destination and level for every panel, including panels added later. While the destination is Off, the Logs tab shows live lines only while it is open.",
			logsHelp: "About panel logs",
			close: "Close",
			descDestination: "Where every panel sends its logs.",
			descHost: "Syslog server name or address, or the full HTTP URL.",
			descPort: "Syslog port on that server.",
			descAlso: "Keep a copy in Home Assistant as well.",
			descAppLevel: "Least severe app message that is sent.",
			descSystemLevel: "Least severe Android message that is sent.",
			destination: "Destination",
			destinationOff: "Off",
			destinationHomeAssistant: "Home Assistant log",
			destinationUdp: "Syslog (UDP)",
			destinationTcp: "Syslog (TCP)",
			destinationHttp: "HTTP",
			destinationSaved: "{endpoint} ({protocol}), saved on {panel}",
			host: "Host or HTTP URL",
			port: "Port",
			alsoHomeAssistant: "Also write to the Home Assistant log",
			appLevel: "App log level",
			systemLevel: "System log level",
			levelOff: "Off",
			levelVerbose: "Verbose",
			levelDebug: "Debug",
			levelInfo: "Info",
			levelWarning: "Warning",
			levelError: "Error",
			levelFatal: "Fatal",
			saving: "Saving…",
			saved: "Saved. Panels that send logs reconnect to take the new setting.",
			errorHost: "Enter a host or HTTP URL.",
			errorSaved: "That saved destination is no longer available. Choose another.",
			errorInvalid: "Check the host, URL and port.",
			errorFailed: "Panel Assistant did not save the setting. Try again.",
			filterPanel: "Panel",
			filterSource: "Source",
			filterPriority: "Minimum level",
			sourceAll: "All sources",
			sourceApp: "App",
			sourceSystem: "System",
			sourceConsole: "Browser console",
			logsOff: "While the log destination is Off, this tab shows live lines only while it is open. Choose a destination in Settings to keep them.",
			logsNotConnected: "{panel} is not connected, so it sends no logs now.",
			logsNotOffered: "{panel} runs an app that does not send its logs to Panel Assistant.",
			openSettings: "Change it in Settings",
			logsHint: "Lines Panel Assistant received from each panel since Home Assistant started, newest first, up to 500 a panel. They are not saved.",
			logsEmpty: "No log lines yet. New lines appear here as panels send them.",
			tabEntities: "Entity filter",
			tabProfiles: "Profiles",
			tabBackups: "Backups",
			pause: "Pause",
			resume: "Resume",
			clear: "Clear",
			follow: "Follow",
			filterText: "Filter lines",
			searchCard: "Panels other apps know",
			searchLabel: "Look for them after Home Assistant starts",
			descSearch: "Once, 15 minutes after Home Assistant starts and only while it is idle, Panel Assistant checks the devices Fully Kiosk, Shelly, ESPHome and the Home Assistant Companion app know, and offers the panels among them under Discovered. Addresses already added are not contacted. Opening Add integration always looks for them.",
			searchSaved: "Saved.",
			descriptions: "Descriptions",
			gesturesCard: "Gestures",
			gestureAbout: "About {gesture}",
			gestureNothing: "Nothing",
			gestureAdd: "Add a gesture",
			gestureAddDesc: "Edges, two fingers, held corners and the wave. One-finger swipes and taps stay with the dashboard's cards. Fixed on every panel: bottom edge swipe up (navigation bar), seven taps top-left (unlock) and touch to wake.",
			gestureChoose: "Choose…",
			gestureRunsInHa: "Runs in Home Assistant with this panel's name and area.",
			gestureHelpHa: "Scripts, automations, area actions and the gesture event run in Home Assistant with the panel's name, its area and the gesture, so one choice works in every room.",
			gestureDiffers: "Differs",
			gestureDiffersLine: "{panel}: {action}.",
			gestureReset: "Reset",
			gestureResetLabel: "Reset {gesture} on {panel} to the All panels value",
			gestureSaved: "Saved. Connected panels take it now; others when they next connect.",
			gestureResetDone: "Reset. That panel follows All panels again.",
			gestureErrorPanel: "That panel is not connected, so its own choice cannot be reset now.",
			gestureErrorRefused: "The panel did not reset its own choice. Try again.",
			gestureTriggerEdgeTop: "Top edge, pull down",
			gestureDescEdgeTop: "Start within 24 dp of the top edge and pull down.",
			gestureTriggerEdgeLeft: "Left edge, swipe in",
			gestureDescEdgeLeft: "One finger from the left edge.",
			gestureTriggerEdgeRight: "Right edge, swipe in",
			gestureDescEdgeRight: "One finger from the right edge.",
			gestureTriggerTwoLeft: "Two fingers, swipe left",
			gestureDescTwoLeft: "Anywhere on the dashboard.",
			gestureTriggerTwoRight: "Two fingers, swipe right",
			gestureDescTwoRight: "Anywhere on the dashboard.",
			gestureTriggerTwoUp: "Two fingers, swipe up",
			gestureDescTwoUp: "Anywhere on the dashboard.",
			gestureTriggerTwoDown: "Two fingers, swipe down",
			gestureDescTwoDown: "Anywhere on the dashboard.",
			gestureTriggerTwoDoubleTap: "Two fingers, double tap",
			gestureDescTwoDoubleTap: "Anywhere on the dashboard.",
			gestureTriggerHoldTopLeft: "Hold top-left corner",
			gestureDescHoldTopLeft: "About one second. Seven quick taps here still unlock the dashboard lock.",
			gestureTriggerHoldTopRight: "Hold top-right corner",
			gestureDescHoldTopRight: "About one second.",
			gestureTriggerHoldBottomLeft: "Hold bottom-left corner",
			gestureDescHoldBottomLeft: "About one second.",
			gestureTriggerHoldBottomRight: "Hold bottom-right corner",
			gestureDescHoldBottomRight: "About one second.",
			gestureTriggerWave: "Wave while dark",
			gestureDescWave: "A hand passed over the panel while the screen is off. Panels with a proximity sensor only.",
			gestureGroupNavigation: "Navigation",
			gestureGroupDashboards: "Dashboards",
			gestureGroupScreen: "Screen",
			gestureGroupPanel: "Panel",
			gestureGroupCameras: "Cameras",
			gestureGroupAssist: "Assist",
			gestureGroupScripts: "Scripts",
			gestureGroupAutomations: "Automations",
			gestureGroupArea: "This panel's area",
			gestureGroupHomeAssistant: "Home Assistant",
			gestureGroupMedia: "Media",
			gestureTargetDashboards: "Open {name}",
			gestureTargetCameras: "Show {name}",
			gestureTargetScripts: "Run {name}",
			gestureTargetAutomations: "Trigger {name}",
			gestureActionBack: "Back",
			gestureActionNextView: "Next view",
			gestureActionPreviousView: "Previous view",
			gestureActionDefaultDashboard: "Default dashboard",
			gestureActionReload: "Reload the page",
			gestureActionSearch: "Quick search",
			gestureActionWake: "Wake the screen",
			gestureActionScreenOff: "Turn the screen off",
			gestureActionScreensaver: "Start or stop the screensaver",
			gestureActionBrightnessUp: "Brightness up",
			gestureActionBrightnessDown: "Brightness down",
			gestureActionNavbar: "Show navigation bar",
			gestureActionSettings: "Open panel settings",
			gestureActionLauncher: "App launcher",
			gestureActionLock: "Lock or unlock the dashboard",
			gestureActionGuide: "Show the gesture guide",
			gestureActionAssist: "Start Assist",
			gestureActionAssistStop: "Stop Assist",
			gestureActionAreaLightsOff: "Lights off in this area",
			gestureActionAreaLightsOn: "Lights on in this area",
			gestureActionEvent: "Send a gesture event",
			gestureActionPlayPause: "Play or pause this panel's media"
		},
		entityFilter: /* @__PURE__ */ JSON.parse("{\"liveUnavailable\":\"Live updates are unavailable. Shown facts may be stale. Reload to reconnect.\",\"prototype\":\"Development\",\"notice\":\"v1.1 development. Each manual choice is stored in the authoritative dashboard document immediately. Stored choices do not change panel entity filters. Earlier preview choices are not imported.\",\"about\":\"About stored choices\",\"details\":\"Dashboard details\",\"title\":\"Server entity filter\",\"dashboard\":\"Dashboard\",\"findings\":\"Findings\",\"findingsHelp\":\"Acknowledge records review for this finding type and view. Accept stores a finite selector expansion in dashboard facts. Restore removes that review and this selector’s approval. Panel entity filters remain unchanged.\",\"noFindings\":\"No findings from this analysis. This does not prove every entity a dashboard might read is covered.\",\"entities\":\"Entities\",\"search\":\"Search this page\",\"entityId\":\"Entity id\",\"addPin\":\"Add pinned entity\",\"entitiesHelp\":\"Each mode change is stored immediately. Automatic clears Pin or Exclude; Pinned stores an inclusion; Excluded stores an exclusion. Tick entities to change several in one edit; ticks are kept from page to page. Pin an entity id known to Home Assistant, including one without a current state. Search only filters this page.\",\"noEntities\":\"No matching entities.\",\"previous\":\"Previous\",\"next\":\"Next\",\"automatic\":\"Automatic\",\"pinned\":\"Pinned\",\"excluded\":\"Excluded\",\"invalidEntity\":\"Enter a lowercase entity id such as light.kitchen, up to 255 characters.\",\"conflict\":\"Stored choices changed elsewhere. Reload the dashboard before choosing an action again.\",\"unknownDashboard\":\"This dashboard is no longer available. Reload the dashboard list.\",\"confirmationRequired\":\"Exclusion needs current dashboard analysis and, for a dashboard reference, its current confirmation. Reload before trying again.\",\"unavailable\":\"Current dashboard analysis is unavailable. Exclusions and selector approvals cannot be stored. Reload to refresh the available facts.\",\"invalidEdit\":\"Panel Assistant refused this stored choice. Review it and try again.\",\"failed\":\"Panel Assistant could not complete this request. Reload before trying again.\",\"excludeConfirm\":\"The saved dashboard references {entity}. Store an exclusion for this entity? Panel entity filters remain unchanged.\",\"loading\":\"Loading stored dashboard facts…\",\"noDashboards\":\"No dashboards are available.\",\"saving\":\"Storing choice…\",\"saved\":\"Manual choice stored. Panel entity filters are unchanged.\",\"configReference\":\"Dashboard reference\",\"candidate\":\"Candidate\",\"manual\":\"Stored manual choice\",\"modeFor\":\"Mode for {entity}\",\"page\":\"{first}–{last} of {total}\",\"summary\":\"{static} dashboard references · {candidates} candidates · {pins} stored pins · {exclusions} stored exclusions\",\"analyzedAt\":\"Analyzed {time} · revision {revision}\",\"notAnalyzed\":\"This dashboard has not been analyzed yet.\",\"findingSource\":\"View: {view} · {source}\",\"findingSize\":\"Size: {size}\",\"findingLimit\":\"Size: {size} · limit: {limit}\",\"reload\":\"Reload\",\"snapshotChanged\":\"Dashboard facts changed while paging. Reload before continuing.\",\"staleIncarnation\":\"This dashboard was replaced. Reload before choosing an action again.\",\"unknownEntity\":\"Home Assistant does not know this entity id. Pinned and Excluded require a current state or entity registry entry.\",\"storageError\":\"Panel Assistant could not confirm storage. Reload to check the stored choices.\",\"unauthorized\":\"Administrator access is required. Reload after restoring access.\",\"observed\":\"Observed\",\"refreshed\":\"Stored dashboard facts reloaded. Panel entity filters are unchanged.\",\"findingAcknowledge\":\"Acknowledge\",\"findingAccept\":\"Accept\",\"findingRestore\":\"Restore\",\"findingAcknowledged\":\"Acknowledged\",\"findingAccepted\":\"Accepted\",\"findingStale\":\"Approval stale\",\"findingAbsent\":\"No longer present\",\"findingPending\":\"No stored decision\",\"findingAcceptConfirm\":\"Store approval for this selector’s {size} entities ({source})? This changes stored dashboard facts; panel entity filters remain unchanged.\",\"findingSaved\":\"Finding decision stored. Panel entity filters are unchanged.\",\"findingChanged\":\"This finding changed or is no longer available. Reload before choosing an action again.\",\"findingNotAcceptable\":\"This finding cannot be accepted. Reload to review current analysis.\",\"findingConfirmationRequired\":\"Acceptance needs current dashboard analysis and its current confirmation. Reload before trying again.\",\"retiredTitle\":\"Retired dashboards\",\"retiredLoad\":\"Load retired documents\",\"retiredHelp\":\"Inspect historical pins. Adoption adds them to the current document for the same dashboard; current exclusions still win. Archived exclusions and finding decisions are not copied. Panel entity filters remain unchanged.\",\"retiredEmpty\":\"No retired documents.\",\"retiredInspect\":\"Inspect pins\",\"retiredAt\":\"Retired {time} · incarnation {incarnation}\",\"retiredCounts\":\"{pins} archived pins · {exclusions} archived exclusions\",\"retiredNoPins\":\"This retired document has no pins.\",\"retiredAdopt\":\"Adopt archived pins\",\"retiredTargetRequired\":\"Select the current document for this dashboard to adopt its archived pins.\",\"retiredConfirm\":\"Adopt all {pins} archived pins from {dashboard} ({incarnation}) into its current document? Current exclusions still win. Archived exclusions and finding decisions are not copied. Panel entity filters remain unchanged.\",\"retiredSaved\":\"Stored {added} pins; {already} already pinned; {skipped} skipped because currently excluded. Panel entity filters are unchanged.\",\"retiredNotFound\":\"This retired document is no longer available. Reload retired documents.\",\"retirementPending\":\"Retirement is incomplete. Pins cannot be adopted yet. Reload after retirement completes.\",\"retiredInvalid\":\"This retired document could not be validated. Its pins cannot be adopted.\",\"retiredAttribution\":\"Historical {mode} choice · {actor} · {time}\",\"activateExclusion\":\"Activate exclusion\",\"inactiveLabel\":\"Inactive exclusion · {reason} · {time}\",\"inactiveUnknown\":\"Inactive exclusion · details unavailable\",\"inactivePanelConflict\":\"Panel conflict\",\"inactivePreviouslyServed\":\"Previously served\",\"inactiveUnverifiedImport\":\"Imported exclusion needs review\",\"inactiveConfirm\":\"Activate the inactive exclusion for {entity} on {dashboard}? Historical reason: {reason} · {time}. {impact} Activation removes any current pin for this entity. This stores an active exclusion; panel entity filters remain unchanged.\",\"inactiveStaticImpact\":\"The current dashboard configuration references this entity. Activation excludes that reference from stored dashboard facts.\",\"inactiveSaved\":\"Exclusion activated and stored. Panel entity filters are unchanged.\",\"inactiveChanged\":\"This inactive exclusion changed or is no longer available. Reload before activating it.\",\"inactiveConfirmationRequired\":\"Activation needs current inactive intent and dashboard confirmation. Reload before trying again.\",\"inactiveCount\":\"{count} inactive exclusions\",\"retiredRemove\":\"Remove archived record\",\"retiredRemoveHelp\":\"Permanently remove this archived record. The current dashboard and panel entity filters stay unchanged.\",\"retiredRemoveConfirm\":\"Permanently remove the archived record for {dashboard}, incarnation {incarnation}? Its archived pins, exclusions and finding choices will be deleted. This cannot be undone. The current dashboard and panel entity filters stay unchanged.\",\"retiredRemoved\":\"Archived record removed.\",\"retiredRemovalMarker\":\"Removal pending · {actor} · {time}\",\"retiredRemoveRetry\":\"Retry removal\",\"retiredRemovalPending\":\"Removal of this archived record is pending. Reload, load the catalogue and explicitly retry removal; inspection and pin adoption are unavailable.\",\"statusUnavailable\":\"Unavailable\",\"documentTitle\":\"Dashboard title: {title}\",\"documentKey\":\"Dashboard key: {key}\",\"registrationStatus\":\"Registration: {status}\",\"registrationRegistered\":\"Registered\",\"registrationMissing\":\"Missing\",\"registrationReplaced\":\"Replaced\",\"observedCount\":\"Retained observed: {count}\",\"clearObserved\":\"Clear learned observations\",\"clearObservedConfirm\":\"Clear all {count} learned observations for {dashboard}? Raw diagnostics and manual choices are retained. This cannot be undone. Panel entity filters remain unchanged.\",\"observedCleared\":\"Learned observations cleared. Raw diagnostics and manual choices are retained. Panel entity filters are unchanged.\",\"reportDay\":\"Report-day {day}\",\"lastChange\":\"Last document-set change: {time} · {added} added · {removed} removed · {reasons}\",\"discoveryTitle\":\"How entities are found\",\"discoveryHelp\":\"Panel Assistant finds the entities this dashboard uses in three places. Each line shows when that place last found something.\",\"discoveryServer\":\"Dashboard configuration: last read {time}; {count} entities found. It is read when the dashboard is saved and at least every hour.\",\"discoveryServerNever\":\"Dashboard configuration: not read yet.\",\"discoveryPanel\":\"Panel reports: panels reported {count} entities, last at {time}; {added} joined the filter because a panel needed them, and {outside} are not in the filter.\",\"discoveryPanelNone\":\"Panel reports: no panel has reported this dashboard in the last 30 days.\",\"discoveryBrowser\":\"Dashboard editor and browsers: {count} entities seen, last at {time}; {outside} of them are not in the filter.\",\"discoveryBrowserNone\":\"Dashboard editor and browsers: not watched. Panel Assistant does not add a script to Home Assistant's pages, so nothing is seen while you edit a dashboard. Saving the dashboard starts the configuration read above.\",\"lastChangeUnavailable\":\"Last document-set change: {status}\",\"coverageStatus\":\"Coverage: {status}\",\"coverageUnqualified\":\"Unqualified\",\"panelConvergence\":\"Panel convergence: {status}\",\"bulkPin\":\"Pin selected\",\"bulkAutomatic\":\"Automatic for selected\",\"bulkExclude\":\"Exclude selected\",\"bulkSelectFirst\":\"Select at least one entity first.\",\"bulkInactive\":\"{count} of the selected entities have an exclusion waiting to be activated. Activate each from its own row, or clear its tick.\",\"bulkExcludeConfirmOne\":\"Store an exclusion for {count} selected entity? Panel entity filters remain unchanged.\",\"bulkExcludeConfirmOther\":\"Store an exclusion for {count} selected entities? Panel entity filters remain unchanged.\",\"bulkExcludeReferenced\":\"The saved dashboard references {count} of them.\",\"bulkSaved\":\"{changed} of {requested} manual choices changed and stored as one edit. Panel entity filters are unchanged.\",\"bulkSavedSkippedOne\":\"{changed} of {requested} manual choices changed and stored as one edit. 1 row was left as it was: Home Assistant has no entity with that name. Panel entity filters are unchanged.\",\"bulkSavedSkippedOther\":\"{changed} of {requested} manual choices changed and stored as one edit. {skipped} rows were left as they were: Home Assistant has no entities with those names. Panel entity filters are unchanged.\",\"selectedNone\":\"None selected\",\"selectedOne\":\"{count} selected\",\"selectedOther\":\"{count} selected\",\"selectPage\":\"Select every entity shown\",\"selectEntity\":\"Select {entity}\",\"columnEntity\":\"Entity\",\"columnChanges\":\"Changes\",\"columnBytes\":\"Data\",\"columnPeriod\":\"last hour / last day\",\"columnReason\":\"Why listed\",\"columnLastRead\":\"Last read\",\"columnMode\":\"Mode\",\"notRecorded\":\"Not recorded\",\"volumeNote\":\"Changes and Data come from Home Assistant's recorder: the state changes it stored for the entity in the last hour and the last day, and the size of the state and attributes they carried. They estimate what a panel subscribed to the entity receives. Green, amber and red mark the lowest, middle and highest third of this dashboard's entities. Reload reads newer figures; Home Assistant works them out at most every five minutes.\",\"volumeUnavailable\":\"Changes and Data are not shown because Home Assistant's recorder is not running.\",\"lastReadReportDay\":\"Last read: {day}\"}"),
		profiles: /* @__PURE__ */ JSON.parse("{\"title\":\"Hardware profiles\",\"note\":\"Shared profiles update their assigned panels automatically when saved. Offline panels update when they reconnect. Supplied profiles stay unchanged; edit a copy to customise one. Use Migration and recovery below to recover a panel.\",\"about\":\"About hardware profiles\",\"library\":\"Profiles and revision history\",\"librarySize\":\"Stored YAML: {size}\",\"delete\":\"Delete revision\",\"deleteConfirm\":\"Permanently delete this revision of “{profile}” from Home Assistant’s library? Copies on panels stay in place. A panel may still need the library copy for recovery.\",\"deleted\":\"Revision deleted from the library.\",\"new\":\"New profile\",\"fork\":\"Edit a copy\",\"discard\":\"Discard edits\",\"yaml\":\"Profile YAML (paste YAML to import)\",\"save\":\"Save profile\",\"target\":\"Target panel\",\"inspect\":\"Refresh panel status\",\"preview\":\"Validate for panel\",\"deliver\":\"Deliver to panel\",\"panelProfiles\":\"Profiles on this panel\",\"capture\":\"Copy panel revision to library\",\"activate\":\"Activate library revision (restart app)\",\"chooseProfile\":\"Choose a profile or revision\",\"choosePanel\":\"Choose a panel\",\"stock\":\"Supplied\",\"custom\":\"Custom\",\"offline\":\"offline\",\"stockHelp\":\"Supplied revisions stay unchanged. Editing saves a custom revision.\",\"customHelp\":\"Editing the latest revision updates all followers. Saving keeps earlier revisions a panel may need.\",\"unsaved\":\"Unsaved edits. Check tests them without saving. Saving a shared profile updates its followers.\",\"keepDraft\":\"Save or discard your edits before choosing another profile.\",\"forkHelp\":\"Edit and save an independent custom profile. Existing followers keep their current profile.\",\"failed\":\"The operation failed. Refresh and try again.\",\"working\":\"Working…\",\"saved\":\"Profile saved to the library.\",\"refreshed\":\"Panel status refreshed.\",\"validated\":\"Validation returned. Review the details before delivery.\",\"delivered\":\"Revision delivered. The current panel profile was kept.\",\"activationRequested\":\"Activation requested. Refresh status after the app restarts to verify the active revision.\",\"refused\":\"The panel did not complete this operation. Review the details.\",\"activationState\":\"Activation state\",\"active\":\"Active profile\",\"reportedProfile\":\"Reported profile\",\"reload\":\"Reload library and assignments\",\"profileType\":\"Supplied panel type\",\"chooseType\":\"Choose a panel type\",\"assignType\":\"Use profile as shared type default\",\"clearType\":\"Clear shared type default\",\"assignPanel\":\"Use profile for this panel\",\"clearPanel\":\"Clear panel override\",\"storedAssignments\":\"Stored assignments (panel override takes precedence)\",\"desired\":\"Desired profile\",\"assignmentSaved\":\"Assignment saved. Assigned panels will update automatically.\",\"offlineDesired\":\"Panel offline. Its saved assignment is retained and updates when it reconnects. The running profile is not yet confirmed.\",\"reconcile\":\"Deliver assigned revision to this panel\",\"reconcileResult\":\"Delivery results received. Assigned panels also update automatically; check the confirmed running status below.\",\"migrate\":\"Capture panel inventory into library\",\"migration\":\"Refresh capture receipt\",\"migrationComplete\":\"Capture complete for the exported inventory.\",\"migrationIncomplete\":\"Capture incomplete. Retained local revisions and recovery references are listed below.\",\"migrationBound\":\"Capture preserves original revisions and recovery references. Matching effective settings can share one managed profile. This receipt is not a full backup and does not permit removal of panel originals.\",\"noMigration\":\"No inventory capture receipt for this panel.\",\"recovery\":\"Retained recovery bytes\",\"chooseRecovery\":\"Choose a version\",\"recoveryHelp\":\"Recovery bytes are kept separately from usable library profiles. Export preserves the exact retained YAML; it does not validate, assign or activate it.\",\"export\":\"Export exact recovery YAML\",\"exported\":\"Exact recovery YAML exported.\",\"storageLoading\":\"Loading profile storage…\",\"storageReady\":\"Profile storage is writable.\",\"storageReadOnly\":\"Profile storage is read-only. Saving and assignments are off; profiles can still be viewed and checked.\",\"storageUnreadable\":\"Profile storage could not be read. Central changes are disabled. The displayed supplied profiles do not represent an empty, healthy library. Reload after restoring storage.\",\"conflict\":\"The library changed. Your draft was kept and assignments refreshed. Review the current state, then retry your intended action explicitly.\",\"selection\":\"Panel selection\",\"stateAssigned\":\"Revision assigned\",\"stateUnassigned\":\"No assignment\",\"stateAmbiguous\":\"Assignment is ambiguous: multiple panel types or defaults match. Review the matching types and shared defaults; use an explicit panel override if needed.\",\"statePending\":\"Waiting for automatic profile update\",\"stateDelivered\":\"Revision delivered; activation unchanged\",\"stateRefused\":\"Delivery refused\",\"assignmentChanged\":\"Assignments changed during delivery. Completed deliveries are retained below. Current assignments were refreshed; review them before retrying explicitly.\",\"validate\":\"Validate\",\"validating\":\"Validating YAML…\",\"validationNeedsPanel\":\"Checking needs a connected panel. Choose one under Check on.\",\"valid\":\"Valid profile.\",\"incompatible\":\"Profile is not compatible; fix the reported issues.\",\"invalidProfile\":\"Invalid profile\",\"noIssues\":\"No validation issues.\",\"notValidated\":\"Not checked yet. Check tests this YAML on the panel without saving it.\",\"yamlChanged\":\"YAML changed. Check it before saving.\",\"yamlChangedIssue\":\"YAML changed; check it to refresh issues.\",\"lineColumn\":\"line {line}:{column}\",\"deliverSection\":\"Panel tools\",\"assignSection\":\"Shared type default\",\"selectAuto\":\"Use automatic\",\"rollback\":\"Roll back\",\"selectAutoConfirm\":\"Use automatic profile selection on {panel}? The panel app may restart.\",\"rollbackConfirm\":\"Roll back {panel} to its last known good profile? The panel app may restart.\",\"automaticRecoveryUncertain\":\"This panel does not report which profile automatic selection will use. Panel Assistant’s default profile may replace the profile chosen by the panel.\",\"centralRecoveryManaged\":\"A central assignment or the default profile policy can override this recovery action.\",\"recoverySection\":\"Migration and recovery\",\"validationTitle\":\"Validation\",\"comparedActive\":\"Compared with active\",\"comparePending\":\"Check the current YAML to compare it with the running profile.\",\"compareNoChanges\":\"No semantic changes from the active profile.\",\"compareUnset\":\"(unset)\",\"assignHelp\":\"Use one shared profile for panels matching the same supplied type. Saving edits automatically updates all panels following that profile.\",\"panelOverrideSection\":\"Use a different profile for one panel\",\"panelOverrideHelp\":\"Any panel can use a different whole profile. Choose the target under Panel tools, then set its override. Clearing it returns to the shared type default.\",\"effectiveTypeDefault\":\"Effective source: shared type default\",\"effectivePanelOverride\":\"Effective source: per-panel override\",\"effectiveUnassigned\":\"Effective source: no assignment\",\"effectiveAmbiguous\":\"Effective source: unresolved matching types\",\"effectiveUnavailable\":\"Effective source: not freshly resolved\",\"saveFollowers\":\"Saving updates {count} following panels automatically. Offline panels update when they reconnect.\",\"saveProfile\":\"Saving advances this shared profile. Panels using it update automatically.\",\"copyHelp\":\"This is an independent copy. Existing followers keep their current profile.\",\"openProfileFirst\":\"The profile is not open in the editor. Choose it again to send it.\",\"saveNew\":\"Saving adds a new custom profile.\",\"sharedReplaced\":\"Someone else changed or deleted this profile since you opened it. Use Edit a copy to keep your edits as a new profile, or Discard to load the current version.\",\"copyNeedsChange\":\"This YAML already exists as a custom profile. Change the copy before saving; existing profiles and their followers are unchanged.\",\"revisionHistory\":\"Earlier revision (read-only); edit a copy to use it separately.\",\"followingSection\":\"Automatic profile updates\",\"followingHelp\":\"Supplied profiles follow distribution updates automatically. Shared profiles follow saved edits. Only panels waiting or needing attention are listed here.\",\"desiredRevision\":\"Desired revision\",\"appliedRevision\":\"Confirmed running revision\",\"stateOffline\":\"Waiting for panel to reconnect\",\"stateApplying\":\"Applying profile\",\"stateApplied\":\"Applied\",\"stateRejected\":\"Profile rejected; last working profile retained\",\"stateRolledBack\":\"Profile rolled back; last working profile retained\",\"stateUnsupported\":\"Panel app update required for automatic profiles\",\"stateError\":\"Profile update failed\",\"stateUnknown\":\"Not confirmed\",\"noFollowers\":\"No panels are available.\",\"discoveryActive\":\"Profile discovery rules are active.\",\"discoveryPending\":\"Profile discovery rules are waiting to start.\",\"discoveryFailed\":\"Some profile discovery rules could not start.\",\"discoverySection\":\"Discovery\",\"migrationGroups\":\"Matching effective settings share one profile. Original revisions and labels remain in the receipt.\",\"sourceRevisions\":\"Original revisions\",\"savedFollowing\":\"Profile saved. Following panels update automatically.\",\"historical\":\"Earlier revision\",\"editingShared\":\"Editing shared profile\",\"fleetHelp\":\"Start with the profiles reported by your panels and their saved assignments. Turn the switch off to browse the rest of the library.\",\"fleetReading\":\"Reading profiles from your panels…\",\"fleetUnknown\":\"Some panels could not be read. Their current profile usage is unknown.\",\"fleetEmpty\":\"No matching library profiles are reported or assigned. Turn the switch off to browse every profile, or copy a panel revision into the library using Panel tools.\",\"fleetOnlyOnPanel\":\"This exact revision is only on the panel. Use Panel tools to copy it into the library.\",\"fleetCount\":\"Reporting panels: {count}\",\"usageSection\":\"Where this profile is used\",\"usageHelp\":\"Reported panel profiles and saved assignments are shown separately. Matching hardware alone does not mean a profile is in use.\",\"usageNone\":\"No panels reported this profile.\",\"usageFollowing\":\"Following this profile\",\"usageLastObserved\":\"Last observed profile; current use is not confirmed\",\"updatesSummary\":\"{enrolled} of {total} panels enrolled · {current} up to date · {waiting} waiting · {attention} need attention\",\"updateSource\":\"Update source\",\"sourceSupplied\":\"Supplied profile automatically\",\"sourceType\":\"Shared type default\",\"sourcePanel\":\"Per-panel override\",\"sourceAssigned\":\"Saved assignment\",\"sourceNotEnrolled\":\"Not enrolled\",\"stateCurrent\":\"Up to date\",\"runningUnknown\":\"Running profile not confirmed\",\"updateTarget\":\"Update target\",\"stateNotEnrolled\":\"Not enrolled\",\"effectiveSupplied\":\"Effective source: supplied automatic default\",\"viewFleetOnly\":\"Only profiles your panels use\",\"panelsSection\":\"Your panels\",\"panelsHelp\":\"A panel uses the profile for its hardware automatically unless you choose another one here.\",\"panelsCount\":\"{count} panels\",\"panelsAttention\":\"{count} need attention\",\"panelsOffline\":\"{count} offline\",\"columnPanel\":\"Panel\",\"columnProfile\":\"Profile\",\"columnState\":\"State\",\"profileFor\":\"Profile for {panel}\",\"automatic\":\"Automatic\",\"automaticNamed\":\"Automatic · {profile}\",\"everyType\":\"{profile} · every {type}\",\"stateUpToDate\":\"Up to date\",\"stateRunning\":\"Running\",\"offlineShort\":\"Offline\",\"updatesOnReconnect\":\"Updates when it reconnects\",\"keptLastWorking\":\"Kept its last working profile\",\"sendAgain\":\"Send again\",\"editSection\":\"Edit a profile\",\"profileMenu\":\"Profile\",\"groupUsed\":\"Used by your panels\",\"groupEarlier\":\"Earlier versions of {profile}\",\"groupCustom\":\"Other custom profiles\",\"groupSupplied\":\"Other supplied profiles\",\"readOnlyVersion\":\"Version {label} (read-only)\",\"usedBy\":\"Used by {panels}.\",\"yamlLines\":\"Profile YAML · {count} lines\",\"openFull\":\"Open full window\",\"closeFull\":\"Close full window\",\"grip\":\"Drag to show more lines\",\"deleteVersion\":\"Delete this version…\",\"checkSection\":\"Check on a panel\",\"checkOn\":\"Check on\",\"check\":\"Check\",\"checkHelp\":\"The panel tests the profile without saving or using it.\",\"sendSection\":\"Send\",\"saveNothing\":\"Nothing to save yet.\",\"tryOn\":\"Try on {panel}\",\"tryOnHelp\":\"Switches {panel} to this profile. Other panels keep theirs; change it back under Your panels.\",\"tryNeedsSave\":\"Save the profile first.\",\"useForType\":\"Use for every {type}\",\"useForTypeHelp\":\"Panels with this hardware that use their automatic profile switch to it. Panels you chose a profile for keep theirs.\",\"stopForType\":\"Stop using for every {type}\",\"stopForTypeHelp\":\"Those panels go back to their automatic profile.\",\"noType\":\"Open a profile to use it for every panel with its hardware.\",\"toolsSub\":\"· what one panel has installed\",\"toolsPanel\":\"Panel\",\"refresh\":\"Refresh\",\"installedNone\":\"Nothing on this panel is running or matches its hardware.\",\"installedOffline\":\"{panel} is offline.\",\"installedReading\":\"Reading {panel}…\",\"chipRunning\":\"Running\",\"chipSwitching\":\"Switching to\",\"chipLastRunning\":\"Last seen running\",\"chipLastSwitching\":\"Last seen switching to\",\"rowAuto\":\"chosen automatically for this hardware\",\"rowPinned\":\"chosen for this panel\",\"rowMatches\":\"matches this hardware\",\"copyToLibrary\":\"Copy to library\",\"useThis\":\"Use this one\",\"matchedOn\":\"Matched on {predicates}\",\"matchPredicate\":\"{field}, {actual} (rule: {operator} “{value}”)\",\"matchProductName\":\"product name\",\"matchModel\":\"model\",\"matchDevice\":\"device\",\"matchEquals\":\"equals\",\"matchStartsWith\":\"starts with\",\"matchContains\":\"contains\",\"panelFacts\":\"This panel reports product name {product}, model {model} and device {device}. Supplied profiles are matched on these.\",\"lastReply\":\"Last panel reply\",\"recoveryTitle\":\"Recovery\",\"recoverySub\":\"· when a panel's profile goes wrong\",\"recoveryFor\":\"For {panel} (chosen under Check on and Panel tools). Each one may restart the panel app.\",\"goAutomatic\":\"Go back to automatic\",\"rollBackLast\":\"Roll back to last working profile\",\"previousVersions\":\"Previous versions\",\"openInEditor\":\"Open in editor\",\"previousHelp\":\"Opens the version in Edit a profile as a new, unsaved profile. Nothing changes until you save it.\",\"openedCopy\":\"Opened as a new, unsaved profile. Nothing changes until you save it.\",\"runsProfile\":\"Runs {profile}\",\"lastRanProfile\":\"Last seen running {profile}\",\"rowSelected\":\"chosen for this panel, not running yet\",\"chooseTypeHelp\":\"Choose the hardware this custom profile is for.\"}"),
		backups: {
			reclaimPending: "Panel backup cleanup is pending.",
			reclaimCompleted: "Panel backup cleanup completed.",
			reclaimRetained: "Local backup files were kept on the panel.",
			reclaimFailed: "Panel backup cleanup could not finish.",
			reclaimBytes: "Freed {size} on the panel.",
			reclaimBusy: "The panel is busy.",
			reclaimOffline: "The panel is offline.",
			reclaimUnsupported: "This version of the panel app does not support cleanup.",
			reclaimChanged: "The local backup changed before cleanup.",
			reclaimLocalRecovery: "The panel still needs a local recovery copy.",
			reclaimAmbiguous: "The local backup could not be verified.",
			reclaimDeleteFailed: "The panel could not remove the local backup.",
			reclaimCentralUnavailable: "The recovery copy in Home Assistant could not be verified.",
			reclaimExpired: "The cleanup request expired.",
			reclaimReadOnly: "The panel’s storage is read-only.",
			reclaimTransferFailed: "The local backup could not be copied to Home Assistant.",
			recoveryFiles: "Manual recovery files",
			recoveryFilesHelp: "Download a SQLite file for manual recovery.",
			backupPinned: "This backup is still needed for panel backup cleanup.",
			intro: "Panel Assistant keeps a copy of each panel's settings: every day, whenever they change and before each app update. Restore puts a panel back as it was; a new panel can start from an old panel's backup.",
			loading: "Reading the backups…",
			loadFailed: "The backups could not be read.",
			noPanels: "No panels have been added yet.",
			removed: "Removed",
			removedPanelName: "{panel} (removed)",
			lastBackup: "Last backup {time} · {reason}",
			noBackups: "No backups yet",
			automaticBackupsUnavailable: "Automatic backups need a connected panel app that can back up without approval. Back up now may ask for approval on the panel.",
			whenBackedUp: "The first backup is taken at the next daily check, or now with Back up now.",
			checkStored: "Last check {time}: settings had changed, so a backup was kept",
			checkUnchanged: "Last check {time}: nothing had changed",
			checkFailed: "Last check {time}: the panel could not be backed up",
			notChecked: "Not checked yet",
			spaceUsed: "Its backups use {size}",
			removedNote: "Removed from Home Assistant on {removed}. Its backups are deleted on {due}; until then a new panel can be restored from one of them.",
			triggerScheduled: "Daily backup",
			triggerChange: "Settings changed",
			triggerBeforeUpdate: "Before an app update",
			triggerBeforeRestore: "Before a restore",
			triggerManual: "Backed up on request",
			backupsOne: "1 backup kept",
			backupsMany: "{count} backups kept",
			appBuild: "app build {build}",
			backUpNow: "Back up now",
			backingUp: "Backing up…",
			backedUp: "Backed up.",
			backUpFailed: "The panel could not be backed up. It needs to be connected to Home Assistant.",
			download: "Download",
			downloadFailed: "The backup could not be downloaded.",
			restore: "Restore…",
			delete: "Delete",
			deleteConfirm: "Delete the backup from {time}? This cannot be undone.",
			deleted: "Backup deleted.",
			deleteFailed: "The backup could not be deleted.",
			notKept: "That backup is no longer kept.",
			fromAnother: "Restore from another panel",
			fromAnotherHelp: "For a panel that replaces another: start from the old panel's backup.",
			chooseBackup: "Choose a backup",
			restoreTitle: "Restore {panel} to its backup from {time}?",
			restoreTitleOther: "Restore {panel} from the backup of {source} from {time}?",
			previewing: "Asking {panel} what this backup would change…",
			previewNoSummary: "The panel gave no summary of what would change.",
			previewSettings: "Settings to restore: {count}",
			previewProfiles: "Panel profiles to restore: {count}",
			previewWakeWords: "Wake words to restore: {count}",
			previewCompanion: "The Home Assistant Companion app sign-in would be restored.",
			previewSkipped: "Left out, because they do not apply to this panel: {items}",
			previewRestart: "The panel restarts to finish.",
			previewStateUnavailable: "Some saved state could not be read from this backup and will be left as it is.",
			restoreSafety: "Before restoring, Panel Assistant keeps a backup of {panel} as it is now, so this can be undone.",
			restoreNow: "Restore now",
			cancel: "Cancel",
			close: "Close",
			restoring: "Backing up {panel}, then restoring…",
			restoreStarted: "{panel} is restoring the backup now.",
			restoreNotBackedUp: "The panel could not be backed up first, so nothing was restored.",
			restoreRefused: "The panel did not restore the backup: {reason}",
			restoreFailed: "The restore could not be started. Nothing was changed.",
			notConnected: "The panel needs to be connected to Panel Assistant to restore. Nothing was changed.",
			panelBusy: "The panel is busy with another operation, such as an update. Nothing was changed; try again when it finishes.",
			previewFailed: "The panel could not preview this backup, so nothing was changed. It needs to be connected to Home Assistant."
		},
		overview: {
			empty: "No panels are attached to Home Assistant yet.",
			summaryPanels: "{count} panels",
			summaryPanelsOne: "{count} panel",
			summaryOnline: "{count} online",
			summaryAttention: "{count} need attention",
			summaryAttentionOne: "{count} needs attention",
			summaryRestarting: "{count} restarting",
			summaryOffline: "{count} offline",
			statusOnline: "Online",
			statusConnected: "Connected",
			statusAttention: "Attention",
			statusOffline: "Offline",
			statusNotLoaded: "Not loaded",
			statusRestarting: "Restarting",
			status_another_home_assistant: "Signed in to another Home Assistant",
			status_cannot_reach_home_assistant: "Cannot reach Home Assistant",
			status_certificate_untrusted: "Does not trust Home Assistant's certificate",
			status_not_signed_in: "Not signed in to Home Assistant",
			restart_update: "Updating · back in about a minute",
			restart_settings: "Applying settings · back shortly",
			restart_recovery: "Recovering · back shortly",
			restart_reboot: "Rebooting · back in about a minute",
			repairOpen: "A Repair is open for this panel",
			moreRepairs: "{text} (+{count} more)",
			fix: "Fix",
			app: "App",
			update: "update {version}",
			updateOpen: "Open this update to install it",
			address: "Address",
			up: "Up",
			lastSeen: "Last seen",
			ago: "{time} ago",
			cpu: "CPU",
			memory: "Memory",
			soc: "SoC",
			wifi: "Wi-Fi",
			screen: "Screen",
			brightness: "Brightness",
			off: "off",
			dashboard: "Dashboard",
			dashboardTitle: "Shows the dashboard, or reloads it when it is already showing",
			identify: "Identify",
			identifying: "Identifying…",
			view: "View and control",
			viewOnly: "View",
			reboot: "Reboot",
			rebootNow: "Reboot now",
			cancel: "Cancel",
			failed: "Couldn't reach {panel}. Nothing was changed.",
			whyOffline: "Controls return when the panel reconnects.",
			whyRestarting: "Controls return when the panel is back.",
			whyNoSession: "Controls return when the panel connects to Panel Assistant.",
			refresh: "↻ Refresh",
			close: "Close",
			back: "← Back",
			launcher: "Launcher",
			androidSettings: "Android settings",
			capturing: "Capturing the screen…",
			tapHint: "Click the picture to tap the panel there.",
			viewOnlyHint: "This panel can show its screen but cannot take taps.",
			shotFailed: "The panel did not send a screenshot. Try Refresh.",
			sendingTap: "Sending tap…",
			tapDone: "Tap sent. Screenshot updated.",
			tapUnknown: "The tap's outcome is unknown; capturing the screen…",
			tapUnknownDone: "The tap's outcome is unknown; this is the panel's screen now.",
			sending: "Sending…",
			sentShort: "Sent.",
			sent: "Sent; capturing the screen…",
			sentDone: "Sent. Screenshot updated.",
			commandFailed: "The panel did not apply that. Nothing was changed."
		}
	},
	cs: {
		sidebar: {
			reportOpen: "Odeslat vývojáři",
			reportDisclosure: "Odesláním zprávy předáte vývojáři údaje o panelu a případná dostupná nedávná varování z panelu prostřednictvím neveřejné služby podpory.",
			reportPreview: "Náhled zprávy",
			reportCopy: "Zkopírovat zprávu",
			reportReference: "Referenční číslo zprávy",
			reportCopyReference: "Zkopírovat referenční číslo",
			reportClose: "Zavřít",
			reportSend: "Odeslat",
			reportLoading: "Připravuje se zpráva…",
			reportSending: "Zpráva se odesílá…",
			reportSent: "Zpráva byla odeslána.",
			reportRefresh: "Zpráva už není dostupná. Zavřete a znovu otevřete toto dialogové okno, aby se zpráva obnovila.",
			reportLoadFailed: "Zprávu se nepodařilo připravit. Pro další pokus zavřete a znovu otevřete toto dialogové okno.",
			reportSendFailed: "Zprávu se nepodařilo odeslat. Pro další pokus vyberte „Odeslat“.",
			reportCopied: "Zkopírováno do schránky.",
			reportSelected: "Text je označený. Použijte příkaz pro kopírování na svém zařízení.",
			title: "Panel Assistant",
			versionLabel: "{version}, sestavení {build}",
			menu: "Otevřít navigaci",
			choosePanel: "Panel",
			more: "Další možnosti",
			addPanel: "Přidat panel",
			integrationSettings: "Nastavení integrace",
			device: "Zařízení tohoto panelu v Home Assistant",
			showDevice: "Zobrazit zařízení",
			github: "GitHub",
			unreachable: "nedostupný",
			connectionDetails: "Podrobnosti o připojení",
			connectionPoll: "Poslední úspěšná kontrola stavu: {time} ({age}).",
			connectionNoPoll: "Dosud nebyla zaznamenána žádná úspěšná kontrola stavu.",
			connectionSessionUp: "Panel má aktivní relaci se službou Home Assistant.",
			connectionSessionDown: "Panel nemá aktivní relaci se službou Home Assistant.",
			connectionAttempt: "Home Assistant se pokusil připojit k adrese {address}: {outcome}.",
			connectionNoAttempt: "Pro aktuální adresu nebyla zaznamenána žádná přímá kontrola stavu.",
			connectionSeconds: "před {count} s",
			connectionMinutes: "před {count} min",
			connectionHours: "před {count} h",
			connectionDays: "před {count} d",
			connectionTimeout: "vypršel časový limit kontroly stavu",
			connectionRefused: "připojení bylo odmítnuto",
			connectionTls: "zabezpečené připojení selhalo",
			connectionDns: "adresu se nepodařilo přeložit",
			connectionInvalid: "kontrola stavu obdržela neplatnou odpověď",
			connectionIdentity: "identita zařízení, které odpovědělo, neodpovídá tomuto panelu",
			connectionFailed: "kontrola stavu selhala",
			connectionAnswered: "panel odpověděl na požadavek na kontrolu stavu",
			restarting: "Restartování ({reason})",
			restartingNext: "Tento panel bude automaticky znovu dostupný. Stránku není třeba obnovovat.",
			not_loaded: "nenačtený",
			opening: "Otevírání panelu {panel}…",
			loadingHint: "Chvilku strpení",
			empty: "Zatím nejsou připojené žádné panely.",
			failed: "Panel se nepodařilo otevřít. Brzy proběhne další pokus.",
			admin: "Tuto stránku musí otevřít správce.",
			unreachableBody: "Home Assistant se k tomuto panelu momentálně nedostane.",
			notLoadedBody: "Tento panel není v Home Assistant načtený.",
			closed: "Tento panel byl zavřen.",
			frameTitle: "Rozhraní panelu",
			picklesStory: "Panda Pickles utekl a tropí neplechu. Je pomalý a tvrdohlavý, takže dostat ho zpátky může chvíli trvat.",
			unreachableNext: "Zkontrolujte, že je panel zapnutý a připojený k vaší síti.",
			notLoadedNext: "Otevřete Nastavení integrace a zkontrolujte připojení tohoto panelu.",
			failedNext: "Chvíli počkejte, než to zkusíme znovu, nebo vyberte jiný panel.",
			closedNext: "Vyberte jiný panel nebo počkejte, až se tento panel znovu připojí.",
			pillOpening: "Otevírání",
			pillUnreachable: "Nedostupný",
			pillNotLoaded: "Nenačtený",
			pillRetrying: "Opakování",
			pillClosed: "Zavřeno"
		},
		updateIndicator: {
			updateStatus: "Aktualizace Panel Assistant",
			updatePrereleaseOn: "Aktualizace na předběžné verze jsou zapnuté.",
			updatePrereleaseOff: "Aktualizace na předběžné verze jsou vypnuté.",
			updatePrereleaseDisabled: "Na stránce zařízení HACS v části Zakázané entity otevřete položku Předběžná verze. V jejím nastavení zapněte volbu Povoleno a vyberte Aktualizovat. Až se přepínač Předběžná verze zobrazí, zapněte ho.",
			updatePrereleaseUnknown: "Stav aktualizací na předběžné verze není dostupný.",
			updateOpenStore: "Otevřít nastavení obchodu",
			updateOpenHacsDevice: "Otevřít zařízení HACS",
			updateAvailable: "Panel Assistant {version} je k dispozici",
			updateInstalling: "Instaluje se Panel Assistant {version}…",
			updateCurrent: "Máte verzi {version}.",
			updateNotes: "Poznámky k vydání",
			updateInstall: "Instalovat…",
			updateRestartTitle: "Dokončete aktualizaci restartováním Home Assistant",
			updateRestartDetail: "Verze {installed} je nainstalována. Až do restartu Home Assistant poběží verze {loaded}.",
			updateRestart: "Restartovat…",
			updateRestartConfirm: "Restartovat Home Assistant nyní? Během restartu nebude dostupný.",
			updateRestartNow: "Restartovat",
			updateCancel: "Zrušit",
			updateRestartFailed: "Home Assistant se nepodařilo restartovat: {error}"
		},
		haInstall: {
			title: "Nainstalovat Panel Assistant na panel",
			introduction: "Připojte panel k tomuto počítači kabelem USB. Nové okno ho najde a nainstaluje aplikaci.",
			release: "Verze",
			loading: "Načítání verzí…",
			catalogError: "Seznam verzí se nepodařilo načíst.",
			empty: "Zatím nejsou dostupné žádné verze. Zkuste to znovu později.",
			choose: "Doporučená verze",
			otherVersions: "Vybrat jinou verzi",
			testing: "testovací verze",
			devBuild: "výv.",
			retry: "Zkusit znovu",
			start: "Pokračovat",
			cancel: "Zrušit",
			ready: "",
			unavailable: "Instalátor není dostupný. Aktualizujte Panel Assistant a pak to zkuste znovu.",
			admin: "Požádejte správce Home Assistant o instalaci panelů.",
			waiting: "Pokračujte v novém okně.",
			preparing: "Příprava aplikace…",
			downloading: "Příprava aplikace…",
			verifying: "Příprava aplikace…",
			verified: "Pokračujte v novém okně.",
			installed: "Panel Assistant je nainstalován. Dokončete nastavení panelu v okně, které jste otevřeli pro instalaci, a poté zavřete tuto kartu.",
			cancelled: "Zrušeno.",
			popup_blocked: "Prohlížeč zablokoval nové okno. Povolte pro tuto stránku vyskakovací okna a pak stiskněte Pokračovat.",
			invalid_request: "Nejprve vyberte verzi.",
			failed: "To se nepodařilo. Stiskněte Pokračovat a zkuste to znovu."
		},
		installer: {
			title: "Nastavte svůj panel",
			preparing: "Příprava aplikace…",
			preparingSlow: "Aplikace se stále připravuje. Nechte kartu Home Assistant otevřenou.",
			connectHeading: "Připojte svůj panel",
			connectBody: "Připojte panel k tomuto počítači kabelem USB a pak stiskněte Najít můj panel.",
			usbDebugging: "Ladění přes USB musí být zapnuté v nastavení pro vývojáře na panelu.",
			usbDebuggingHelp: "Jak to zapnout",
			connect: "Najít můj panel",
			allowHeading: "Povolit tento počítač",
			allowBody: "Na panelu zaškrtněte „Vždy povolit z tohoto počítače“ a klepněte na Povolit, aby ho Panel Assistant mohl později aktualizovat bez kabelu.",
			checkingPanel: "Kontrola panelu…",
			confirmHeading: "Připraveno k instalaci",
			confirmBody: "Tímto nainstalujete aplikaci a nastavíte ji jako domovskou obrazovku panelu. Panel Assistant vaše ostatní aplikace neodstraní ani nevypne.",
			install: "Nainstalovat",
			restartedDifferentVersion: "Předchozí pokus o instalaci používal jinou verzi. Ten pokus byl ponechán stranou.",
			alreadyInstalledHeading: "Už nainstalováno",
			alreadyInstalledBody: "Tato verze už na vašem panelu je. Pokračujte a dokončete nastavení; nic se nekopíruje ani znovu neinstaluje.",
			continueSetup: "Pokračovat",
			progressHeading: "Instalace",
			stepCopying: "Kopírování aplikace do panelu…",
			stepFinishingCopy: "Dokončování kopírování…",
			stepInstalling: "Instalování…",
			stepStarting: "Spouštění aplikace…",
			stepPermissions: "Poskytování toho, co aplikace potřebuje k běhu…",
			stepOpening: "Otevírání nastavení panelu…",
			stepWebView: "Aktualizace jádra prohlížeče panelu…",
			stepWebViewUpdated: "Jádro prohlížeče panelu je aktuální.",
			stepWebViewKept: "Jádro prohlížeče panelu bylo ponecháno beze změny.",
			keepConnected: "Nechte kabel připojený, dokud se proces nedokončí.",
			doneHeading: "Nainstalováno",
			doneOpening: "Přesměrování na nastavení panelu…",
			doneManual: "Dokončete nastavení na obrazovce panelu.",
			openSetup: "Otevřít nastavení panelu",
			errorHeading: "To se nepodařilo",
			tryAgain: "Zkusit znovu",
			backToHa: "Zpět do Home Assistant",
			details: "Podrobnosti pro podporu",
			unsupported: "Tento prohlížeč nedokáže komunikovat se zařízeními USB. Otevřete tuto stránku v prohlížeči Chrome nebo Edge na počítači.",
			handoffFailure: "Aplikaci se nepodařilo získat z Home Assistant. Vraťte se do Home Assistant a začněte znovu.",
			noSelection: "Nebyl vybrán žádný panel. Stiskněte Najít můj panel a vyberte ho ze seznamu nebo zkuste jiný kabel: některé kabely panel napájejí, ale nepřenášejí data.",
			connectionTimeout: "Panel neodpověděl. Zkontrolujte, že je kabel pevně připojený, nebo ho vyměňte: kabel může panel napájet a přitom nepřenášet data.",
			disconnected: "Panel byl odpojen. Znovu ho připojte, počkejte, až se spustí, a pak stiskněte Zkusit znovu.",
			cancelled: "Zrušeno.",
			pageClosed: "Stránka byla zavřena.",
			progress: "Průběh",
			installProgress: "Průběh instalace",
			licenses: "Licence třetích stran",
			doneAnotherHomeAssistant: "Tento panel je přihlášen k jiné instanci Home Assistant. Chcete-li jej připojit sem, změňte na panelu instanci Home Assistant a přihlaste se.",
			reconnectedHeading: "Panel Assistant se k panelu znovu dostane",
			reconnectedBody: "Aplikace už na panelu je, takže se nic neinstalovalo. Home Assistant ji teď může aktualizovat přes vaši síť."
		},
		errors: {
			installErrorGeneric: "Něco se pokazilo. Nechte panel připojený a stiskněte Zkusit znovu.",
			installErrorUsbBusy: "Připojení USB používá jiná aplikace. Zavřete ostatní aplikace používající připojení USB panelu a poté stiskněte Zkusit znovu.",
			installErrorBusy: "Panel je zaneprázdněný jinou instalací. Počkejte minutu a pak to zkuste znovu.",
			installErrorStorage: "Tento prohlížeč nedokázal uložit průběh. Povolte tomuto webu ukládání dat a pak to zkuste znovu.",
			installErrorTarget: "Byl připojen jiný panel. Připojte stejný panel a zkuste to znovu.",
			installErrorArtifact: "Staženou aplikaci se nepodařilo ověřit. Vraťte se do Home Assistant a začněte znovu.",
			installErrorNotClean: "Tento panel už aplikaci má. Aktualizujte ji z Home Assistant.",
			installErrorIncompatible: "Tento panel nedokáže spustit tuto verzi aplikace.",
			installErrorConnection: "Spojení s panelem se přerušilo. Nechte ho připojený a stiskněte Zkusit znovu.",
			installErrorHealth: "Aplikace je nainstalovaná, ale ještě se nespustila. Chvíli počkejte a pak to zkuste znovu.",
			installErrorPermissions: "Aplikace je nainstalovaná, ale její oprávnění se nepodařilo ověřit. Zkusit to znovu je bezpečné: nechte panel připojený a stiskněte Zkusit znovu."
		},
		journey: {
			version: "Verze",
			connect: "Připojit",
			install: "Nainstalovat",
			setup: "Nastavit"
		},
		sidebarReason: {
			update: "aktualizace",
			settings: "nastavení",
			recovery: "obnova",
			reboot: "restart"
		},
		support: {
			stopped: "Zastaveno",
			cause: "Příčina",
			failedCheck: "Neúspěšná kontrola",
			error: "Chyba",
			release: "Verze",
			panel: "Panel",
			copied: "Zkopírováno",
			savedProgress: "Uložený průběh",
			earlierCopy: "Dřívější kopie",
			stagedCopy: "Připravená kopie",
			setAside: "Odloženo",
			alreadyInstalled: "Už nainstalováno",
			permissions: "Oprávnění",
			setupAddress: "Adresa nastavení",
			setupHandover: "Předání nastavení",
			displaySizing: "Velikost zobrazení a textu",
			networkAdb: "ADB přes síť",
			copiedDetail: "Odesláno {bytes} bajtů; čeká se na potvrzení panelu",
			none: "žádné",
			setupMissing: "nenalezeno; nastavení pokračuje na panelu",
			webview: "WebView"
		},
		allPanels: {
			menu: "Nabídka",
			allPanels: "Všechny panely",
			panelsGroup: "Panely",
			tabOverview: "Přehled",
			tabSettings: "Nastavení",
			tabLogs: "Protokoly",
			logsCard: "Protokoly panelů",
			logsCardHelp: "Jeden cíl a jedna úroveň protokolování pro všechny panely včetně těch, které přidáte později. Pokud je cíl nastaven na „Vypnuto“, na kartě Protokoly se nové řádky zobrazují v reálném čase jen po dobu, kdy je otevřená.",
			logsHelp: "O protokolech panelů",
			close: "Zavřít",
			descDestination: "Kam každý panel odesílá své protokoly.",
			descHost: "Název nebo adresa serveru Syslog nebo úplná HTTP URL.",
			descPort: "Port služby Syslog na tomto serveru.",
			descAlso: "Uchovávat kopii také v Home Assistant.",
			descAppLevel: "Nejnižší závažnost zpráv aplikace, které se odesílají.",
			descSystemLevel: "Nejnižší závažnost zpráv systému Android, které se odesílají.",
			destination: "Cíl",
			destinationOff: "Vypnuto",
			destinationHomeAssistant: "Protokol Home Assistant",
			destinationUdp: "Syslog (UDP)",
			destinationTcp: "Syslog (TCP)",
			destinationHttp: "HTTP",
			destinationSaved: "{endpoint} ({protocol}), uloženo na panelu {panel}",
			host: "Hostitel nebo HTTP URL",
			port: "Port",
			alsoHomeAssistant: "Zapisovat také do protokolu Home Assistant",
			appLevel: "Úroveň protokolu aplikace",
			systemLevel: "Úroveň systémového protokolu",
			levelOff: "Vypnuto",
			levelVerbose: "Podrobné",
			levelDebug: "Ladění",
			levelInfo: "Informace",
			levelWarning: "Varování",
			levelError: "Chyba",
			levelFatal: "Kritická chyba",
			saving: "Ukládání…",
			saved: "Uloženo. Panely, které odesílají protokoly, se znovu připojí, aby převzaly nové nastavení.",
			errorHost: "Zadejte hostitele nebo HTTP URL.",
			errorSaved: "Tento uložený cíl již není dostupný. Vyberte jiný.",
			errorInvalid: "Zkontrolujte hostitele, URL a port.",
			errorFailed: "Panel Assistant nastavení neuložil. Zkuste to znovu.",
			filterPanel: "Panel",
			filterSource: "Zdroj",
			filterPriority: "Minimální úroveň",
			sourceAll: "Všechny zdroje",
			sourceApp: "Aplikace",
			sourceSystem: "Systém",
			sourceConsole: "Konzole prohlížeče",
			logsOff: "Pokud je cíl protokolů nastaven na „Vypnuto“, na této kartě se nové řádky zobrazují v reálném čase jen po dobu, kdy je otevřená. Chcete-li je uchovat, zvolte cíl v Nastavení.",
			logsNotConnected: "Panel {panel} není připojen, a proto nyní neodesílá žádné protokoly.",
			logsNotOffered: "Na panelu {panel} běží aplikace, která své protokoly do Panel Assistant neodesílá.",
			openSettings: "Změnit v Nastavení",
			logsHint: "Řádky, které Panel Assistant přijal od každého panelu od spuštění Home Assistant, od nejnovějších, nejvýše 500 na panel. Neukládají se.",
			logsEmpty: "Zatím žádné řádky protokolu. Nové řádky se zde objeví, jakmile je panely odešlou.",
			tabEntities: "Filtr entit",
			tabProfiles: "Profily",
			tabBackups: "Zálohy",
			pause: "Pozastavit",
			resume: "Pokračovat",
			clear: "Vymazat",
			follow: "Sledovat nové řádky",
			filterText: "Filtrovat řádky",
			searchCard: "Panely známé jiným aplikacím",
			searchLabel: "Vyhledat je po spuštění Home Assistant",
			descSearch: "Panel Assistant jednorázově, 15 minut po spuštění Home Assistant a pouze v době jeho nečinnosti, zkontroluje zařízení známá aplikacím Fully Kiosk, Shelly, ESPHome a Home Assistant Companion a nalezené panely nabídne v části Objeveno. Již přidané adresy nekontaktuje. Otevření Přidat integraci je vyhledá vždy.",
			searchSaved: "Uloženo.",
			descriptions: "Popisy",
			gesturesCard: "Gesta",
			gestureAbout: "O gestu „{gesture}“",
			gestureNothing: "Žádná akce",
			gestureAdd: "Přidat gesto",
			gestureAddDesc: "Edges, two fingers, held corners and the wave. One-finger swipes and taps stay with the dashboard's cards. Fixed on every panel: bottom edge swipe up (navigation bar), seven taps top-left (unlock) and touch to wake.",
			gestureChoose: "Vybrat…",
			gestureRunsInHa: "Spustí se v Home Assistant s názvem tohoto panelu a jeho oblastí.",
			gestureHelpHa: "Skripty, automatizace, akce v oblasti i událost gesta se spouštějí v Home Assistant s názvem panelu, jeho oblastí a gestem. Stejná volba tak funguje v každé místnosti.",
			gestureDiffers: "Liší se",
			gestureDiffersLine: "{panel}: {action}.",
			gestureReset: "Obnovit",
			gestureResetLabel: "Obnovit gesto „{gesture}“ na panelu {panel} podle nastavení „Všechny panely“",
			gestureSaved: "Uloženo. Připojené panely použijí nastavení hned, ostatní při příštím připojení.",
			gestureResetDone: "Obnoveno. Panel se opět řídí nastavením „Všechny panely“.",
			gestureErrorPanel: "Panel není připojený, takže jeho vlastní nastavení teď nelze obnovit.",
			gestureErrorRefused: "Panel neobnovil vlastní nastavení. Zkuste to znovu.",
			gestureTriggerEdgeTop: "Přejetí dolů od horního okraje",
			gestureDescEdgeTop: "Začněte nejvýše 24 dp od horního okraje a přejeďte dolů.",
			gestureTriggerEdgeLeft: "Přejetí dovnitř od levého okraje",
			gestureDescEdgeLeft: "Jedním prstem od levého okraje.",
			gestureTriggerEdgeRight: "Přejetí dovnitř od pravého okraje",
			gestureDescEdgeRight: "Jedním prstem od pravého okraje.",
			gestureTriggerTwoLeft: "Přejetí dvěma prsty doleva",
			gestureDescTwoLeft: "Kdekoli na ovládacím panelu.",
			gestureTriggerTwoRight: "Přejetí dvěma prsty doprava",
			gestureDescTwoRight: "Kdekoli na ovládacím panelu.",
			gestureTriggerTwoUp: "Přejetí dvěma prsty nahoru",
			gestureDescTwoUp: "Kdekoli na ovládacím panelu.",
			gestureTriggerTwoDown: "Přejetí dvěma prsty dolů",
			gestureDescTwoDown: "Kdekoli na ovládacím panelu.",
			gestureTriggerTwoDoubleTap: "Dvojité klepnutí dvěma prsty",
			gestureDescTwoDoubleTap: "Kdekoli na ovládacím panelu.",
			gestureTriggerHoldTopLeft: "Podržení levého horního rohu",
			gestureDescHoldTopLeft: "Přibližně jednu sekundu. Sedm rychlých klepnutí v tomto rohu i nadále odemkne ovládací panel.",
			gestureTriggerHoldTopRight: "Podržení pravého horního rohu",
			gestureDescHoldTopRight: "Přibližně jednu sekundu.",
			gestureTriggerHoldBottomLeft: "Podržení levého dolního rohu",
			gestureDescHoldBottomLeft: "Přibližně jednu sekundu.",
			gestureTriggerHoldBottomRight: "Podržení pravého dolního rohu",
			gestureDescHoldBottomRight: "Přibližně jednu sekundu.",
			gestureTriggerWave: "Mávnutí při vypnuté obrazovce",
			gestureDescWave: "Máchněte rukou nad panelem, když je obrazovka vypnutá. Jen u panelů se snímačem přiblížení.",
			gestureGroupNavigation: "Navigace",
			gestureGroupDashboards: "Ovládací panely",
			gestureGroupScreen: "Obrazovka",
			gestureGroupPanel: "Panel",
			gestureGroupCameras: "Kamery",
			gestureGroupAssist: "Assist",
			gestureGroupScripts: "Skripty",
			gestureGroupAutomations: "Automatizace",
			gestureGroupArea: "Oblast tohoto panelu",
			gestureGroupHomeAssistant: "Home Assistant",
			gestureGroupMedia: "Média",
			gestureTargetDashboards: "Otevřít {name}",
			gestureTargetCameras: "Zobrazit {name}",
			gestureTargetScripts: "Spustit {name}",
			gestureTargetAutomations: "Spustit {name}",
			gestureActionBack: "Zpět",
			gestureActionNextView: "Další zobrazení",
			gestureActionPreviousView: "Předchozí zobrazení",
			gestureActionDefaultDashboard: "Výchozí ovládací panel",
			gestureActionReload: "Znovu načíst stránku",
			gestureActionSearch: "Rychlé hledání",
			gestureActionWake: "Probudit obrazovku",
			gestureActionScreenOff: "Vypnout obrazovku",
			gestureActionScreensaver: "Spustit nebo zastavit spořič",
			gestureActionBrightnessUp: "Zvýšit jas",
			gestureActionBrightnessDown: "Snížit jas",
			gestureActionNavbar: "Zobrazit navigační lištu",
			gestureActionSettings: "Otevřít nastavení panelu",
			gestureActionLauncher: "Spouštěč aplikací",
			gestureActionLock: "Zamknout nebo odemknout ovládací panel",
			gestureActionGuide: "Zobrazit přehled gest",
			gestureActionAssist: "Spustit Assist",
			gestureActionAssistStop: "Zastavit Assist",
			gestureActionAreaLightsOff: "Zhasnout světla v této oblasti",
			gestureActionAreaLightsOn: "Rozsvítit světla v této oblasti",
			gestureActionEvent: "Odeslat událost gesta",
			gestureActionPlayPause: "Přehrát nebo pozastavit média panelu"
		},
		entityFilter: /* @__PURE__ */ JSON.parse("{\"liveUnavailable\":\"Průběžné aktualizace nejsou dostupné. Zobrazené údaje mohou být zastaralé. Znovu načtěte pro obnovení spojení.\",\"prototype\":\"Development\",\"notice\":\"v1.1 development. Each manual choice is stored in the authoritative dashboard document immediately. Stored choices do not change panel entity filters. Earlier preview choices are not imported.\",\"about\":\"O uložených volbách\",\"details\":\"Podrobnosti přehledu\",\"title\":\"Serverový filtr entit\",\"dashboard\":\"Přehled\",\"findings\":\"Zjištění\",\"findingsHelp\":\"Volba „Vzít na vědomí“ zaznamená kontrolu tohoto typu zjištění v tomto zobrazení. Volba „Schválit“ uloží do údajů o přehledu konečný seznam entit odpovídajících selektoru. Volba „Obnovit stav“ zruší záznam o kontrole i schválení tohoto selektoru. Filtry entit na panelech zůstanou beze změny.\",\"noFindings\":\"Analýza nepřinesla žádná zjištění. To neprokazuje, že jsou pokryty všechny entity, jejichž údaje může přehled číst.\",\"entities\":\"Entity\",\"search\":\"Hledat na této stránce\",\"entityId\":\"ID entity\",\"addPin\":\"Připnout entitu\",\"entitiesHelp\":\"Každá změna režimu se ihned uloží. Režim „Automaticky“ ruší připnutí nebo vyloučení. Režim „Připnuto“ uloží zahrnutí entity, režim „Vyloučeno“ uloží její vyloučení. Zaškrtnutím entit je můžete změnit v jediné úpravě. Zaškrtnutí zůstávají zachována při přechodu mezi stránkami. Připnout můžete identifikátor entity, kterou Home Assistant zná, i když entita nemá aktuální stav. Vyhledávání filtruje pouze tuto stránku.\",\"noEntities\":\"Žádné odpovídající entity.\",\"previous\":\"Předchozí\",\"next\":\"Další\",\"automatic\":\"Automaticky\",\"pinned\":\"Připnuto\",\"excluded\":\"Vyloučeno\",\"invalidEntity\":\"Zadejte ID entity malými písmeny, například light.kitchen, o délce nejvýše 255 znaků.\",\"conflict\":\"Uložené volby se změnily jinde. Před dalším výběrem akce načtěte přehled znovu.\",\"unknownDashboard\":\"Tento přehled už není dostupný. Načtěte seznam přehledů znovu.\",\"confirmationRequired\":\"K vyloučení je potřeba aktuální analýza přehledu. Pokud přehled na entitu odkazuje, je potřeba i aktuální potvrzení vyloučení. Před dalším pokusem načtěte údaje znovu.\",\"unavailable\":\"Aktuální analýza přehledu není dostupná. Vyloučení ani schválení selektorů nelze uložit. Načtěte údaje znovu, abyste získali dostupné aktuální údaje.\",\"invalidEdit\":\"Panel Assistant tuto volbu odmítl uložit. Zkontrolujte ji a zkuste to znovu.\",\"failed\":\"Panel Assistant tento požadavek nedokázal dokončit. Před dalším pokusem načtěte údaje znovu.\",\"excludeConfirm\":\"Uložený přehled odkazuje na entitu {entity}. Uložit její vyloučení? Filtry entit na panelech zůstanou beze změny.\",\"loading\":\"Načítání uložených údajů o přehledu…\",\"noDashboards\":\"Nejsou dostupné žádné přehledy.\",\"saving\":\"Ukládání volby…\",\"saved\":\"Ruční volba byla uložena. Filtry entit na panelech zůstaly beze změny.\",\"configReference\":\"Odkaz v přehledu\",\"candidate\":\"Kandidát\",\"manual\":\"Uložená ruční volba\",\"modeFor\":\"Režim pro {entity}\",\"page\":\"{first}–{last} z {total}\",\"summary\":\"Odkazy v přehledu: {static} · kandidáti: {candidates} · uložená připnutí: {pins} · uložená vyloučení: {exclusions}\",\"analyzedAt\":\"Analyzováno {time} · revize {revision}\",\"notAnalyzed\":\"Tento přehled zatím nebyl analyzován.\",\"findingSource\":\"Zobrazení: {view} · {source}\",\"findingSize\":\"Velikost: {size}\",\"findingLimit\":\"Velikost: {size} · limit: {limit}\",\"reload\":\"Načíst znovu\",\"snapshotChanged\":\"Údaje o přehledu se při procházení stránek změnily. Před pokračováním je načtěte znovu.\",\"staleIncarnation\":\"Tento přehled byl nahrazen. Před dalším výběrem akce načtěte údaje znovu.\",\"unknownEntity\":\"Home Assistant toto ID entity nezná. Režimy „Připnuto“ a „Vyloučeno“ vyžadují aktuální stav entity nebo záznam v registru entit.\",\"storageError\":\"Panel Assistant nemohl potvrdit uložení. Načtěte údaje znovu a zkontrolujte uložené volby.\",\"unauthorized\":\"Je vyžadován přístup správce. Po obnovení přístupu načtěte údaje znovu.\",\"observed\":\"Pozorováno\",\"refreshed\":\"Uložené údaje o přehledu byly znovu načteny. Filtry entit na panelech zůstaly beze změny.\",\"findingAcknowledge\":\"Vzít na vědomí\",\"findingAccept\":\"Schválit\",\"findingRestore\":\"Obnovit stav\",\"findingAcknowledged\":\"Vzato na vědomí\",\"findingAccepted\":\"Schváleno\",\"findingStale\":\"Schválení už není aktuální\",\"findingAbsent\":\"Již se nevyskytuje\",\"findingPending\":\"Bez uloženého rozhodnutí\",\"findingAcceptConfirm\":\"Uložit schválení pro entity odpovídající tomuto selektoru (celkem {size}, {source})? Tím se změní uložené údaje o přehledu. Filtry entit na panelech zůstanou beze změny.\",\"findingSaved\":\"Rozhodnutí o zjištění bylo uloženo. Filtry entit na panelech zůstaly beze změny.\",\"findingChanged\":\"Toto zjištění se změnilo nebo už není dostupné. Před dalším výběrem akce načtěte údaje znovu.\",\"findingNotAcceptable\":\"Toto zjištění nelze schválit. Načtěte údaje znovu a zkontrolujte aktuální analýzu.\",\"findingConfirmationRequired\":\"Ke schválení je potřeba aktuální analýza přehledu a potvrzení odpovídající této analýze. Před dalším pokusem načtěte údaje znovu.\",\"retiredTitle\":\"Archivované přehledy\",\"retiredLoad\":\"Načíst katalog archivovaných dokumentů\",\"retiredHelp\":\"Prohlédněte si dřívější připnutí entit. Převzetím se přidají do aktuálního dokumentu téhož přehledu. Aktuální vyloučení mají stále přednost. Archivovaná vyloučení a rozhodnutí o zjištěních se nekopírují. Filtry entit na panelech zůstanou beze změny.\",\"retiredEmpty\":\"Žádné archivované dokumenty.\",\"retiredInspect\":\"Prohlédnout připnutí\",\"retiredAt\":\"Archivováno {time} · instance {incarnation}\",\"retiredCounts\":\"Archivovaná připnutí: {pins} · archivovaná vyloučení: {exclusions}\",\"retiredNoPins\":\"Tento archivovaný dokument neobsahuje žádná připnutí.\",\"retiredAdopt\":\"Převzít archivovaná připnutí\",\"retiredTargetRequired\":\"Chcete-li převzít archivovaná připnutí, vyberte aktuální dokument tohoto přehledu.\",\"retiredConfirm\":\"Převzít všechna archivovaná připnutí (celkem {pins}) přehledu {dashboard} (instance {incarnation}) do jeho aktuálního dokumentu? Aktuální vyloučení mají stále přednost. Archivovaná vyloučení a rozhodnutí o zjištěních se nekopírují. Filtry entit na panelech zůstanou beze změny.\",\"retiredSaved\":\"Uložená připnutí: {added} · již připnuto: {already} · přeskočeno kvůli aktuálnímu vyloučení: {skipped}. Filtry entit na panelech zůstaly beze změny.\",\"retiredNotFound\":\"Tento archivovaný dokument už není dostupný. Načtěte archivované dokumenty znovu.\",\"retirementPending\":\"Archivace ještě není dokončena. Připnutí zatím nelze převzít. Po dokončení archivace načtěte údaje znovu.\",\"retiredInvalid\":\"Tento archivovaný dokument se nepodařilo ověřit. Jeho připnutí nelze převzít.\",\"retiredAttribution\":\"Dřívější volba „{mode}“ · {actor} · {time}\",\"activateExclusion\":\"Aktivovat vyloučení\",\"inactiveLabel\":\"Neaktivní vyloučení · {reason} · {time}\",\"inactiveUnknown\":\"Neaktivní vyloučení · podrobnosti nejsou dostupné\",\"inactivePanelConflict\":\"Konflikt s panelem\",\"inactivePreviouslyServed\":\"Server již tento panel obsluhoval\",\"inactiveUnverifiedImport\":\"Importované vyloučení vyžaduje kontrolu\",\"inactiveConfirm\":\"Aktivovat neaktivní vyloučení entity {entity} v přehledu {dashboard}? Dřívější důvod: {reason} · {time}. {impact} Aktivací se zruší případné aktuální připnutí této entity. Uloží se aktivní vyloučení. Filtry entit na panelech zůstanou beze změny.\",\"inactiveStaticImpact\":\"Aktuální konfigurace přehledu odkazuje na tuto entitu. Aktivace vyloučí tento odkaz z uložených údajů o přehledu.\",\"inactiveSaved\":\"Vyloučení bylo aktivováno a uloženo. Filtry entit na panelech zůstaly beze změny.\",\"inactiveChanged\":\"Toto neaktivní vyloučení se změnilo nebo už není dostupné. Před aktivací načtěte údaje znovu.\",\"inactiveConfirmationRequired\":\"K aktivaci je potřeba aktuální záznam o záměru neaktivního vyloučení a potvrzení pro přehled. Před dalším pokusem načtěte údaje znovu.\",\"inactiveCount\":\"Neaktivní vyloučení: {count}\",\"retiredRemove\":\"Odstranit archivovaný záznam\",\"retiredRemoveHelp\":\"Trvale odstraní tento archivovaný záznam. Aktuální přehled a filtry entit na panelech zůstanou beze změny.\",\"retiredRemoveConfirm\":\"Trvale odstranit archivovaný záznam přehledu {dashboard} (instance {incarnation})? Smažou se údaje z tohoto záznamu o připnutí entit, vyloučeních a rozhodnutích o zjištěních. Tuto akci nelze vrátit zpět. Aktuální přehled a filtry entit na panelech zůstanou beze změny.\",\"retiredRemoved\":\"Archivovaný záznam byl odstraněn.\",\"retiredRemovalMarker\":\"Čeká na odstranění · {actor} · {time}\",\"retiredRemoveRetry\":\"Zkusit odstranění znovu\",\"retiredRemovalPending\":\"Odstranění tohoto archivovaného záznamu zatím nebylo dokončeno. Načtěte zobrazení znovu, načtěte katalog a zvolte „Zkusit odstranění znovu“. Záznam nyní nelze prohlížet ani z něj převzít připnuté entity.\",\"statusUnavailable\":\"Nedostupné\",\"documentTitle\":\"Název přehledu: {title}\",\"documentKey\":\"Klíč přehledu: {key}\",\"registrationStatus\":\"Registrace: {status}\",\"registrationRegistered\":\"Zaregistrován\",\"registrationMissing\":\"Chybí\",\"registrationReplaced\":\"Nahrazen\",\"observedCount\":\"Zachovaná pozorování: {count}\",\"clearObserved\":\"Vymazat pozorování z učení\",\"clearObservedConfirm\":\"Vymazat všechna pozorování z učení pro přehled {dashboard} (celkem {count})? Surová diagnostická data a ruční volby zůstanou zachovány. Tuto akci nelze vrátit zpět. Filtry entit na panelech zůstanou beze změny.\",\"observedCleared\":\"Pozorování z učení byla vymazána. Surová diagnostická data a ruční volby zůstaly zachovány. Filtry entit na panelech zůstaly beze změny.\",\"reportDay\":\"Den hlášení {day}\",\"lastChange\":\"Poslední změna množiny entit v dokumentu: {time} · přidáno: {added} · odebráno: {removed} · {reasons}\",\"discoveryTitle\":\"Jak se zjišťují entity\",\"discoveryHelp\":\"Panel Assistant ze tří zdrojů zjišťuje, které entity tento přehled používá. Každý řádek ukazuje, kdy byly v daném zdroji naposledy nalezeny entity.\",\"discoveryServer\":\"Konfigurace přehledu byla naposledy načtena {time}. Počet nalezených entit: {count}. Konfigurace se načítá při uložení přehledu a nejméně jednou za hodinu.\",\"discoveryServerNever\":\"Konfigurace přehledu zatím nebyla načtena.\",\"discoveryPanel\":\"Hlášení z panelů: celkový počet nahlášených entit je {count}, čas posledního hlášení je {time}. Počet entit automaticky přidaných do filtru, protože je některý panel potřeboval: {added}. Mimo filtr: {outside}.\",\"discoveryPanelNone\":\"Hlášení z panelů: za posledních 30 dní žádný panel neposlal hlášení k tomuto přehledu.\",\"discoveryBrowser\":\"Editor přehledu a prohlížeče: počet zaznamenaných entit je {count}, poslední záznam je z {time}. Z nich mimo filtr: {outside}.\",\"discoveryBrowserNone\":\"Editor přehledu a prohlížeče se nesledují. Panel Assistant na stránky systému Home Assistant nepřidává žádný skript, takže při úpravách přehledu žádné entity nezaznamenává. Uložením přehledu se spustí výše uvedené načtení konfigurace.\",\"lastChangeUnavailable\":\"Poslední změna množiny entit v dokumentu: {status}\",\"coverageStatus\":\"Pokrytí: {status}\",\"coverageUnqualified\":\"Nepotvrzeno\",\"panelConvergence\":\"Shoda stavu na panelech: {status}\",\"bulkPin\":\"Připnout vybrané\",\"bulkAutomatic\":\"Automatický režim pro vybrané\",\"bulkExclude\":\"Vyloučit vybrané\",\"bulkSelectFirst\":\"Nejprve vyberte alespoň jednu entitu.\",\"bulkInactive\":\"U {count} z vybraných entit čeká vyloučení na aktivaci. Aktivujte každé vyloučení v příslušném řádku nebo zrušte výběr dané entity.\",\"bulkExcludeConfirmOne\":\"Uložit vyloučení pro {count} vybranou entitu? Filtry entit na panelech zůstanou beze změny.\",\"bulkExcludeConfirmOther\":\"Uložit vyloučení pro vybrané entity ({count})? Filtry entit na panelech zůstanou beze změny.\",\"bulkExcludeReferenced\":\"Uložený přehled odkazuje na {count} z nich.\",\"bulkSaved\":\"Změněno a uloženo v jedné úpravě: {changed} z {requested} ručních voleb. Filtry entit na panelech zůstaly beze změny.\",\"bulkSavedSkippedOne\":\"Změněno a uloženo v jedné úpravě: {changed} z {requested} ručních voleb. Jeden řádek zůstal beze změny, protože Home Assistant nezná entitu s tímto názvem. Filtry entit na panelech zůstaly beze změny.\",\"bulkSavedSkippedOther\":\"Změněno a uloženo v jedné úpravě: {changed} z {requested} ručních voleb. Beze změny zůstalo {skipped} z těchto řádků, protože Home Assistant nezná entity s těmito názvy. Filtry entit na panelech zůstaly beze změny.\",\"selectedNone\":\"Nic nevybráno\",\"selectedOne\":\"Vybráno: {count}\",\"selectedOther\":\"Vybráno: {count}\",\"selectPage\":\"Vybrat všechny zobrazené entity\",\"selectEntity\":\"Vybrat {entity}\",\"columnEntity\":\"Entita\",\"columnChanges\":\"Změny\",\"columnBytes\":\"Data\",\"columnPeriod\":\"poslední hodina / poslední den\",\"columnReason\":\"Důvod zobrazení\",\"columnLastRead\":\"Poslední čtení\",\"columnMode\":\"Režim\",\"notRecorded\":\"Bez záznamu\",\"volumeNote\":\"Údaje ve sloupcích Změny a Data pocházejí ze záznamníku Home Assistant. Jde o změny stavu entity zaznamenané za poslední hodinu a za poslední den a o velikost stavu a atributů obsažených v těchto změnách. Údaje odhadují, co obdrží panel, který tuto entitu odebírá. Zelená, oranžová a červená označují dolní, prostřední a horní třetinu entit tohoto přehledu. Opětovným načtením získáte novější údaje. Home Assistant je vypočítává nejvýše jednou za pět minut.\",\"volumeUnavailable\":\"Údaje ve sloupcích Změny a Data se nezobrazují, protože záznamník Home Assistant není spuštěný.\",\"lastReadReportDay\":\"Poslední čtení: {day}\"}"),
		profiles: /* @__PURE__ */ JSON.parse("{\"title\":\"Hardwarové profily\",\"note\":\"Sdílené profily po uložení automaticky aktualizují přiřazené panely. Panely offline se aktualizují po opětovném připojení. Dodané profily zůstávají beze změny; pro úpravy vytvořte kopii. K obnově panelu použijte níže uvedenou část „Migrace a obnova“.\",\"about\":\"O hardwarových profilech\",\"library\":\"Profily a historie revizí\",\"librarySize\":\"Velikost uložených souborů YAML: {size}\",\"delete\":\"Smazat revizi\",\"deleteConfirm\":\"Trvale smazat tuto revizi profilu „{profile}“ z knihovny Home Assistantu? Kopie na panelech zůstanou. Panel může kopii z knihovny stále potřebovat k obnově.\",\"deleted\":\"Revize byla smazána z knihovny.\",\"new\":\"Nový profil\",\"fork\":\"Upravit kopii\",\"discard\":\"Zahodit úpravy\",\"yaml\":\"YAML profilu (pro import vložte YAML)\",\"save\":\"Uložit profil\",\"target\":\"Cílový panel\",\"inspect\":\"Obnovit stav panelu\",\"preview\":\"Ověřit pro panel\",\"deliver\":\"Odeslat do panelu\",\"panelProfiles\":\"Profily na tomto panelu\",\"capture\":\"Zkopírovat revizi z panelu do knihovny\",\"activate\":\"Aktivovat revizi z knihovny (restartuje aplikaci)\",\"chooseProfile\":\"Vyberte profil nebo revizi\",\"choosePanel\":\"Vyberte panel\",\"stock\":\"Dodané\",\"custom\":\"Vlastní\",\"offline\":\"offline\",\"stockHelp\":\"Dodané revize zůstávají beze změny. Úpravy se ukládají jako vlastní revize.\",\"customHelp\":\"Úprava nejnovější revize aktualizuje všechny panely, které ji používají. Při uložení se zachovají starší revize, které může panel potřebovat.\",\"unsaved\":\"Neuložené úpravy. Tlačítko „Ověřit“ je vyzkouší bez uložení. Uložením sdíleného profilu se aktualizují panely, které jej používají.\",\"keepDraft\":\"Před výběrem jiného profilu úpravy uložte nebo zahoďte.\",\"forkHelp\":\"Upravte a uložte samostatný vlastní profil. Panely, které používají původní profil, si ponechají svůj současný profil.\",\"failed\":\"Operace selhala. Obnovte stav a zkuste to znovu.\",\"working\":\"Pracuji…\",\"saved\":\"Profil uložen do knihovny.\",\"refreshed\":\"Stav panelu byl obnoven.\",\"validated\":\"Ověření vrátilo výsledek. Před odesláním zkontrolujte podrobnosti.\",\"delivered\":\"Revize byla odeslána. Aktuální profil panelu byl zachován.\",\"activationRequested\":\"Aktivace byla vyžádána. Po restartu aplikace obnovte stav a ověřte aktivní revizi.\",\"refused\":\"Panel tuto operaci nedokončil. Zkontrolujte podrobnosti.\",\"activationState\":\"Stav aktivace\",\"active\":\"Aktivní profil\",\"reportedProfile\":\"Hlášený profil\",\"reload\":\"Znovu načíst knihovnu a přiřazení\",\"profileType\":\"Dodaný typ panelu\",\"chooseType\":\"Vyberte typ panelu\",\"assignType\":\"Použít profil jako společný výchozí pro typ\",\"clearType\":\"Zrušit společnou výchozí revizi pro typ\",\"assignPanel\":\"Použít profil pro tento panel\",\"clearPanel\":\"Zrušit výjimku pro panel\",\"storedAssignments\":\"Uložená přiřazení (výjimka pro panel má přednost)\",\"desired\":\"Požadovaný profil\",\"assignmentSaved\":\"Přiřazení uloženo. Přiřazené panely se aktualizují automaticky.\",\"offlineDesired\":\"Panel je offline. Uložené přiřazení zůstává zachováno a použije se po opětovném připojení. Běžící profil zatím není potvrzen.\",\"reconcile\":\"Doručit přiřazenou revizi tomuto panelu\",\"reconcileResult\":\"Výsledky doručení přijaty. Přiřazené panely se aktualizují také automaticky; níže ověřte potvrzený běžící profil.\",\"migrate\":\"Zkopírovat inventář panelu do knihovny\",\"migration\":\"Obnovit záznam o kopírování\",\"migrationComplete\":\"Kopírování exportovaného inventáře dokončeno.\",\"migrationIncomplete\":\"Kopírování není úplné. Zachované místní revize a odkazy pro obnovu jsou uvedeny níže.\",\"migrationBound\":\"Kopírování zachovává původní revize a odkazy pro obnovu. Shodná účinná nastavení mohou sdílet jeden spravovaný profil. Tento záznam není úplnou zálohou a neopravňuje k odstranění originálů z panelu.\",\"noMigration\":\"Pro tento panel neexistuje záznam o kopírování inventáře.\",\"recovery\":\"Zachované bajty pro obnovu\",\"chooseRecovery\":\"Vyberte verzi\",\"recoveryHelp\":\"Bajty pro obnovu se uchovávají odděleně od použitelných profilů knihovny. Export zachová přesné znění uloženého YAML; neověřuje jej, nepřiřazuje ani neaktivuje.\",\"export\":\"Exportovat přesný YAML pro obnovu\",\"exported\":\"Přesný YAML pro obnovu exportován.\",\"storageLoading\":\"Načítání úložiště profilů…\",\"storageReady\":\"Do úložiště profilů lze zapisovat.\",\"storageReadOnly\":\"Úložiště profilů je jen pro čtení. Ukládání a přiřazování není dostupné. Profily lze dál zobrazovat a ověřovat.\",\"storageUnreadable\":\"Úložiště profilů nelze přečíst. Centrální změny jsou zakázány. Zobrazené dodané profily nepředstavují prázdnou a funkční knihovnu. Po obnově úložiště je znovu načtěte.\",\"conflict\":\"Knihovna se změnila. Návrh byl zachován a přiřazení obnovena. Zkontrolujte aktuální stav a pak výslovně zopakujte zamýšlenou akci.\",\"selection\":\"Výběr profilu na panelu\",\"stateAssigned\":\"Revize přiřazena\",\"stateUnassigned\":\"Žádné přiřazení\",\"stateAmbiguous\":\"Přiřazení je nejednoznačné: odpovídá více typů panelu nebo výchozích revizí. Zkontrolujte odpovídající typy a společné výchozí revize; podle potřeby nastavte výslovnou výjimku pro panel.\",\"statePending\":\"Čeká se na automatickou aktualizaci profilu\",\"stateDelivered\":\"Revize doručena; aktivace beze změny\",\"stateRefused\":\"Doručení odmítnuto\",\"assignmentChanged\":\"Přiřazení se během doručování změnila. Dokončená doručení jsou zachována níže. Aktuální přiřazení byla obnovena; před výslovným opakováním je zkontrolujte.\",\"validate\":\"Ověřit\",\"validating\":\"Ověřuji YAML…\",\"validationNeedsPanel\":\"K ověření je potřeba připojený panel. Vyberte jej v poli „Ověřit na“.\",\"valid\":\"Platný profil.\",\"incompatible\":\"Profil není kompatibilní; opravte hlášené problémy.\",\"invalidProfile\":\"Neplatný profil\",\"noIssues\":\"Ověření nezjistilo žádné problémy.\",\"notValidated\":\"Zatím neověřeno. Tlačítko „Ověřit“ tento YAML vyzkouší na panelu bez uložení.\",\"yamlChanged\":\"YAML byl změněn. Před uložením jej ověřte.\",\"yamlChangedIssue\":\"YAML byl změněn. Ověřte jej znovu a aktualizujte tak seznam problémů.\",\"lineColumn\":\"řádek {line}:{column}\",\"deliverSection\":\"Nástroje panelu\",\"assignSection\":\"Společná výchozí revize pro typ\",\"assignHelp\":\"Používejte jeden sdílený profil pro panely odpovídající stejnému dodanému typu. Uložení úprav automaticky aktualizuje všechny panely, které tento profil používají.\",\"panelOverrideSection\":\"Použít jiný profil pro jeden panel\",\"panelOverrideHelp\":\"Kterýkoli panel může používat jiný úplný profil. Vyberte cíl v části Nástroje panelu a nastavte výjimku. Jejím zrušením se vrátíte ke společnému výchozímu profilu pro typ.\",\"effectiveTypeDefault\":\"Použitý zdroj: společná výchozí revize pro typ\",\"effectivePanelOverride\":\"Použitý zdroj: výjimka pro panel\",\"effectiveUnassigned\":\"Použitý zdroj: bez přiřazení\",\"effectiveAmbiguous\":\"Použitý zdroj: nevyřešená shoda typů\",\"effectiveUnavailable\":\"Použitý zdroj: aktuálně nezjištěn\",\"selectAuto\":\"Použít automatický výběr\",\"rollback\":\"Vrátit profil\",\"selectAutoConfirm\":\"Použít automatický výběr profilu na panelu {panel}? Aplikace panelu se může restartovat.\",\"rollbackConfirm\":\"Vrátit panel {panel} k poslednímu funkčnímu profilu? Aplikace panelu se může restartovat.\",\"automaticRecoveryUncertain\":\"Tento panel nehlásí, který profil automatický výběr použije. Výchozí profil Panel Assistantu může profil vybraný panelem nahradit.\",\"centralRecoveryManaged\":\"Centrální přiřazení nebo pravidla pro výchozí profily mohou mít před touto akcí obnovy přednost.\",\"recoverySection\":\"Migrace a obnova\",\"validationTitle\":\"Ověření\",\"comparedActive\":\"Porovnání s aktivním profilem\",\"comparePending\":\"Ověřte aktuální YAML, chcete-li jej porovnat s běžícím profilem.\",\"compareNoChanges\":\"Oproti aktivnímu profilu nejsou žádné významové změny.\",\"compareUnset\":\"(nenastaveno)\",\"saveFollowers\":\"Uložení automaticky aktualizuje panely používající tento profil (počet: {count}). Panely offline se aktualizují po opětovném připojení.\",\"saveProfile\":\"Uložení vytvoří novou revizi tohoto sdíleného profilu. Panely, které jej používají, se aktualizují automaticky.\",\"copyHelp\":\"Toto je samostatná kopie. Panely, které používají původní profil, si ponechají svůj současný profil.\",\"openProfileFirst\":\"Profil není otevřený v editoru. Chcete-li jej odeslat, vyberte jej znovu.\",\"saveNew\":\"Uložením přidáte nový vlastní profil.\",\"sharedReplaced\":\"Od otevření tohoto profilu jej někdo jiný změnil nebo smazal. Pomocí „Upravit kopii“ zachováte své úpravy jako nový profil. Pomocí „Zahodit úpravy“ načtete aktuální verzi.\",\"copyNeedsChange\":\"Tento YAML již existuje jako vlastní profil. Před uložením kopii změňte; stávající profily a panely, které je používají, zůstanou beze změny.\",\"revisionHistory\":\"Starší revize (pouze pro čtení); pro samostatné použití upravte kopii.\",\"followingSection\":\"Automatické aktualizace profilů\",\"followingHelp\":\"Dodané profily automaticky přebírají aktualizace distribuce. Sdílené profily přebírají uložené úpravy. Zde jsou uvedeny pouze panely, které čekají nebo vyžadují pozornost.\",\"desiredRevision\":\"Požadovaná revize\",\"appliedRevision\":\"Potvrzená běžící revize\",\"stateOffline\":\"Čeká se na opětovné připojení panelu\",\"stateApplying\":\"Aplikování profilu\",\"stateApplied\":\"Použito\",\"stateRejected\":\"Profil odmítnut; poslední funkční profil zachován\",\"stateRolledBack\":\"Profil vrácen zpět; poslední funkční profil zachován\",\"stateUnsupported\":\"Automatické profily vyžadují aktualizaci aplikace panelu\",\"stateError\":\"Aktualizace profilu selhala\",\"stateUnknown\":\"Nepotvrzeno\",\"noFollowers\":\"Nejsou k dispozici žádné panely.\",\"discoveryActive\":\"Pravidla vyhledávání z profilů jsou aktivní.\",\"discoveryPending\":\"Pravidla vyhledávání z profilů čekají na spuštění.\",\"discoveryFailed\":\"Některá pravidla vyhledávání z profilů se nepodařilo spustit.\",\"discoverySection\":\"Vyhledávání zařízení\",\"migrationGroups\":\"Shodná účinná nastavení sdílejí jeden profil. Původní revize a názvy zůstávají v záznamu.\",\"sourceRevisions\":\"Původní revize\",\"savedFollowing\":\"Profil uložen. Panely, které jej používají, se aktualizují automaticky.\",\"historical\":\"Starší revize\",\"editingShared\":\"Úprava sdíleného profilu\",\"fleetHelp\":\"Začněte profily hlášenými vašimi panely a jejich uloženými přiřazeními. Vypnutím přepínače můžete procházet zbytek knihovny.\",\"fleetReading\":\"Načítání profilů z vašich panelů…\",\"fleetUnknown\":\"Některé panely se nepodařilo načíst. Jejich aktuální používání profilů není známo.\",\"fleetEmpty\":\"Nejsou hlášeny ani přiřazeny žádné odpovídající profily z knihovny. Vypnutím přepínače zobrazíte všechny profily, nebo pomocí nástrojů panelu zkopírujte revizi panelu do knihovny.\",\"fleetOnlyOnPanel\":\"Tato přesná revize je pouze na panelu. Pomocí nástrojů panelu ji zkopírujte do knihovny.\",\"fleetCount\":\"Hlásící panely: {count}\",\"usageSection\":\"Kde se tento profil používá\",\"usageHelp\":\"Profily hlášené panely a uložená přiřazení se zobrazují odděleně. Samotná shoda hardwaru neznamená, že se profil používá.\",\"usageNone\":\"Žádný panel nehlásil tento profil.\",\"usageFollowing\":\"Sledují tento profil\",\"usageLastObserved\":\"Naposledy zjištěný profil; aktuální používání není potvrzeno\",\"updatesSummary\":\"Zapojené panely: {enrolled} z {total} · aktuální: {current} · čekající: {waiting} · vyžadující pozornost: {attention}\",\"updateSource\":\"Zdroj aktualizace\",\"sourceSupplied\":\"Dodaný profil automaticky\",\"sourceType\":\"Sdílený výchozí profil typu\",\"sourcePanel\":\"Přepsání pro konkrétní panel\",\"sourceAssigned\":\"Uložené přiřazení\",\"sourceNotEnrolled\":\"Nezapojeno\",\"stateCurrent\":\"Aktuální\",\"runningUnknown\":\"Běžící profil není potvrzen\",\"updateTarget\":\"Cíl aktualizace\",\"stateNotEnrolled\":\"Nezapojeno\",\"effectiveSupplied\":\"Skutečný zdroj: dodaný automatický výchozí profil\",\"viewFleetOnly\":\"Pouze profily používané vašimi panely\",\"panelsSection\":\"Vaše panely\",\"panelsHelp\":\"Panel automaticky používá profil pro svůj hardware, pokud zde nevyberete jiný.\",\"panelsCount\":\"Panely: {count}\",\"panelsAttention\":\"Vyžaduje pozornost: {count}\",\"panelsOffline\":\"Offline: {count}\",\"columnPanel\":\"Panel\",\"columnProfile\":\"Profil\",\"columnState\":\"Stav\",\"profileFor\":\"Profil pro {panel}\",\"automatic\":\"Automaticky\",\"automaticNamed\":\"Automaticky · {profile}\",\"everyType\":\"{profile} · pro všechny panely typu {type}\",\"stateUpToDate\":\"Aktuální\",\"stateRunning\":\"Aktivní\",\"offlineShort\":\"Offline\",\"updatesOnReconnect\":\"Aktualizuje se po opětovném připojení\",\"keptLastWorking\":\"Zachován poslední funkční profil\",\"sendAgain\":\"Odeslat znovu\",\"editSection\":\"Upravit profil\",\"profileMenu\":\"Profil\",\"groupUsed\":\"Profily používané vašimi panely\",\"groupEarlier\":\"Starší verze profilu {profile}\",\"groupCustom\":\"Další vlastní profily\",\"groupSupplied\":\"Další dodané profily\",\"readOnlyVersion\":\"Verze {label} (pouze pro čtení)\",\"usedBy\":\"Používají jej: {panels}.\",\"yamlLines\":\"YAML profilu · počet řádků: {count}\",\"openFull\":\"Otevřít v plném zobrazení\",\"closeFull\":\"Zavřít plné zobrazení\",\"grip\":\"Tažením zobrazíte více řádků\",\"deleteVersion\":\"Smazat tuto verzi…\",\"checkSection\":\"Ověřit na panelu\",\"checkOn\":\"Ověřit na\",\"check\":\"Ověřit\",\"checkHelp\":\"Panel profil vyzkouší, aniž by jej uložil nebo začal používat.\",\"sendSection\":\"Odeslat\",\"saveNothing\":\"Zatím není co uložit.\",\"tryOn\":\"Vyzkoušet na panelu {panel}\",\"tryOnHelp\":\"Přepne panel {panel} na tento profil. Ostatní panely si ponechají svůj profil. Změnu můžete vrátit v části „Vaše panely“.\",\"tryNeedsSave\":\"Nejprve profil uložte.\",\"useForType\":\"Použít pro všechny panely typu {type}\",\"useForTypeHelp\":\"Panely s tímto hardwarem, které používají automatický profil, přejdou na tento profil. Panely s ručně vybraným profilem si jej ponechají.\",\"stopForType\":\"Přestat používat pro všechny panely typu {type}\",\"stopForTypeHelp\":\"Tyto panely se vrátí ke svému automatickému profilu.\",\"noType\":\"Otevřete profil, chcete-li jej použít pro všechny panely s odpovídajícím hardwarem.\",\"toolsSub\":\"· profily nainstalované na jednom panelu\",\"toolsPanel\":\"Panel\",\"refresh\":\"Obnovit\",\"installedNone\":\"Na tomto panelu není žádný aktivní profil ani profil odpovídající jeho hardwaru.\",\"installedOffline\":\"Panel {panel} je offline.\",\"installedReading\":\"Načítání údajů z panelu {panel}…\",\"chipRunning\":\"Aktivní\",\"chipSwitching\":\"Přepíná se na tento profil\",\"chipLastRunning\":\"Naposledy hlášen jako aktivní\",\"chipLastSwitching\":\"Naposledy hlášeno přepínání na tento profil\",\"rowAuto\":\"vybráno automaticky pro tento hardware\",\"rowPinned\":\"vybráno pro tento panel\",\"rowMatches\":\"odpovídá tomuto hardwaru\",\"copyToLibrary\":\"Zkopírovat do knihovny\",\"useThis\":\"Použít tento profil\",\"matchedOn\":\"Shoda podle těchto údajů: {predicates}\",\"matchPredicate\":\"{field}: {actual} (pravidlo: {operator} „{value}“)\",\"matchProductName\":\"název produktu\",\"matchModel\":\"model\",\"matchDevice\":\"zařízení\",\"matchEquals\":\"je rovno\",\"matchStartsWith\":\"začíná na\",\"matchContains\":\"obsahuje\",\"panelFacts\":\"Panel hlásí název produktu {product}, model {model} a zařízení {device}. Podle těchto údajů se hledají odpovídající dodané profily.\",\"lastReply\":\"Poslední odpověď panelu\",\"recoveryTitle\":\"Obnova\",\"recoverySub\":\"· při potížích s profilem panelu\",\"recoveryFor\":\"Pro panel {panel} (vybraný pod „Ověřit na“ a v části „Nástroje panelu“). Každá z těchto akcí může restartovat aplikaci na panelu.\",\"goAutomatic\":\"Vrátit se k automatickému výběru\",\"rollBackLast\":\"Obnovit poslední funkční profil\",\"previousVersions\":\"Starší verze\",\"openInEditor\":\"Otevřít v editoru\",\"previousHelp\":\"Otevře verzi v části „Upravit profil“ jako nový, dosud neuložený profil. Do uložení se nic nezmění.\",\"openedCopy\":\"Otevřeno jako nový, dosud neuložený profil. Do uložení se nic nezmění.\",\"runsProfile\":\"Používá profil {profile}\",\"lastRanProfile\":\"Naposledy zjištěný aktivní profil: {profile}\",\"rowSelected\":\"vybráno pro tento panel, zatím neaktivní\",\"chooseTypeHelp\":\"Vyberte hardware, pro který je tento vlastní profil určen.\"}"),
		backups: {
			reclaimPending: "Čeká se na vyčištění záloh na panelu.",
			reclaimCompleted: "Vyčištění záloh na panelu bylo dokončeno.",
			reclaimRetained: "Místní soubory záloh zůstaly na panelu.",
			reclaimFailed: "Vyčištění záloh na panelu se nepodařilo dokončit.",
			reclaimBytes: "Na panelu se uvolnilo {size}.",
			reclaimBusy: "Panel je zaneprázdněn.",
			reclaimOffline: "Panel je offline.",
			reclaimUnsupported: "Tato verze aplikace panelu vyčištění nepodporuje.",
			reclaimChanged: "Místní záloha se před vyčištěním změnila.",
			reclaimLocalRecovery: "Panel stále potřebuje místní kopii pro obnovení.",
			reclaimAmbiguous: "Místní zálohu se nepodařilo ověřit.",
			reclaimDeleteFailed: "Panel nemohl odstranit místní zálohu.",
			reclaimCentralUnavailable: "Kopii pro obnovení v Home Assistantu se nepodařilo ověřit.",
			reclaimExpired: "Platnost požadavku na vyčištění vypršela.",
			reclaimReadOnly: "Úložiště panelu je jen pro čtení.",
			reclaimTransferFailed: "Místní zálohu se nepodařilo zkopírovat do Home Assistantu.",
			recoveryFiles: "Soubory pro ruční obnovení",
			recoveryFilesHelp: "Stáhněte soubor SQLite pro ruční obnovení.",
			backupPinned: "Tato záloha je stále potřeba k vyčištění záloh na panelu.",
			intro: "Panel Assistant uchovává kopii nastavení každého panelu. Vytváří ji každý den, při každé změně nastavení a před každou aktualizací aplikace. Obnovením vrátíte panel do dřívějšího stavu. Nový panel můžete nastavit podle zálohy starého panelu.",
			loading: "Načítání záloh…",
			loadFailed: "Zálohy se nepodařilo načíst.",
			noPanels: "Zatím nebyly přidány žádné panely.",
			removed: "Odebráno",
			removedPanelName: "{panel} (odebráno)",
			lastBackup: "Poslední záloha {time} · {reason}",
			noBackups: "Zatím žádné zálohy",
			automaticBackupsUnavailable: "Automatické zálohy vyžadují připojenou aplikaci panelu, která umí zálohovat bez schválení. Volba „Zálohovat nyní“ může vyžadovat schválení na panelu.",
			whenBackedUp: "První záloha vznikne při příští denní kontrole. Pokud ji chcete vytvořit hned, zvolte „Zálohovat nyní“.",
			checkStored: "Poslední kontrola {time}: nastavení se změnilo, proto byla uložena záloha",
			checkUnchanged: "Poslední kontrola {time}: žádná změna",
			checkFailed: "Poslední kontrola {time}: panel se nepodařilo zálohovat",
			notChecked: "Zatím bez kontroly",
			spaceUsed: "Zálohy tohoto panelu zabírají {size}",
			removedNote: "Panel byl odebrán z Home Assistant dne {removed}. Jeho zálohy budou smazány dne {due}. Do té doby lze z některé z nich obnovit nastavení na novém panelu.",
			triggerScheduled: "Denní záloha",
			triggerChange: "Změna nastavení",
			triggerBeforeUpdate: "Před aktualizací aplikace",
			triggerBeforeRestore: "Před obnovením",
			triggerManual: "Záloha na vyžádání",
			backupsOne: "1 uložená záloha",
			backupsMany: "Počet uložených záloh: {count}",
			appBuild: "sestavení aplikace {build}",
			backUpNow: "Zálohovat nyní",
			backingUp: "Zálohování…",
			backedUp: "Záloha byla vytvořena.",
			backUpFailed: "Panel se nepodařilo zálohovat. Musí být připojen k Home Assistant.",
			download: "Stáhnout",
			downloadFailed: "Zálohu se nepodařilo stáhnout.",
			restore: "Obnovit…",
			delete: "Smazat",
			deleteConfirm: "Smazat zálohu z {time}? Tuto akci nelze vrátit zpět.",
			deleted: "Záloha byla smazána.",
			deleteFailed: "Zálohu se nepodařilo smazat.",
			notKept: "Tato záloha už není k dispozici.",
			fromAnother: "Obnovit ze zálohy jiného panelu",
			fromAnotherHelp: "Pokud panel nahrazuje jiný panel, můžete začít se zálohou původního panelu.",
			chooseBackup: "Vyberte zálohu",
			restoreTitle: "Obnovit nastavení panelu {panel} z jeho zálohy z {time}?",
			restoreTitleOther: "Obnovit nastavení panelu {panel} ze zálohy panelu {source} z {time}?",
			previewing: "Zjišťuje se, co by tato záloha na panelu {panel} změnila…",
			previewNoSummary: "Panel neposkytl přehled změn, které by se provedly.",
			previewSettings: "Počet nastavení k obnovení: {count}",
			previewProfiles: "Počet profilů panelu k obnovení: {count}",
			previewWakeWords: "Počet aktivačních slov k obnovení: {count}",
			previewCompanion: "Obnovilo by se přihlášení v aplikaci Home Assistant Companion.",
			previewSkipped: "Vynecháno, protože se to tohoto panelu netýká: {items}",
			previewRestart: "Pro dokončení se panel restartuje.",
			previewStateUnavailable: "Část uloženého stavu se z této zálohy nepodařilo načíst. Příslušná data zůstanou beze změny.",
			restoreSafety: "Před obnovením Panel Assistant uloží zálohu aktuálního stavu panelu {panel}, aby bylo možné obnovení vrátit zpět.",
			restoreNow: "Obnovit nyní",
			cancel: "Zrušit",
			close: "Zavřít",
			restoring: "Zálohuje se panel {panel}, potom se spustí obnovení…",
			restoreStarted: "Na panelu {panel} právě probíhá obnovení ze zálohy.",
			restoreNotBackedUp: "Nepodařilo se nejprve vytvořit zálohu panelu, proto se nic neobnovilo.",
			restoreRefused: "Panel neprovedl obnovení ze zálohy: {reason}",
			restoreFailed: "Obnovení se nepodařilo spustit. Nic se nezměnilo.",
			notConnected: "K obnovení musí být panel připojen k Panel Assistant. Nic se nezměnilo.",
			panelBusy: "Na panelu probíhá jiná operace, například aktualizace. Nic se nezměnilo. Zkuste to znovu po jejím dokončení.",
			previewFailed: "Panel nemohl zobrazit náhled obnovení z této zálohy, proto se nic nezměnilo. Musí být připojen k Home Assistant."
		},
		overview: {
			empty: "K Home Assistant zatím nejsou připojené žádné panely.",
			summaryPanels: "Panely: {count}",
			summaryPanelsOne: "{count} panel",
			summaryOnline: "Online: {count}",
			summaryAttention: "Vyžaduje pozornost: {count}",
			summaryAttentionOne: "{count} vyžaduje pozornost",
			summaryRestarting: "Probíhá restart: {count}",
			summaryOffline: "Offline: {count}",
			statusOnline: "Online",
			statusConnected: "Připojený",
			statusAttention: "Vyžaduje pozornost",
			statusOffline: "Offline",
			statusNotLoaded: "Nenačtený",
			statusRestarting: "Restartuje se",
			status_another_home_assistant: "Přihlášený k jiné instanci Home Assistant",
			status_cannot_reach_home_assistant: "Nelze se spojit s Home Assistant",
			status_certificate_untrusted: "Certifikát Home Assistant není důvěryhodný",
			status_not_signed_in: "Nepřihlášený k Home Assistant",
			restart_update: "Probíhá aktualizace · panel bude dostupný asi za minutu",
			restart_settings: "Aplikují se nastavení · panel bude za chvíli dostupný",
			restart_recovery: "Probíhá obnova · panel bude za chvíli dostupný",
			restart_reboot: "Probíhá restart · panel bude dostupný asi za minutu",
			repairOpen: "V části Opravy je pro tento panel otevřená položka",
			moreRepairs: "{text} (+{count})",
			fix: "Opravit",
			app: "Aplikace",
			update: "aktualizace {version}",
			updateOpen: "Otevřete tuto aktualizaci, abyste ji mohli nainstalovat.",
			address: "Adresa",
			up: "Doba provozu",
			lastSeen: "Naposledy zaznamenán",
			ago: "před {time}",
			cpu: "CPU",
			memory: "Paměť",
			soc: "SoC",
			wifi: "Wi-Fi",
			screen: "Obrazovka",
			brightness: "Jas",
			off: "vypnuto",
			dashboard: "Ovládací panel",
			dashboardTitle: "Zobrazí ovládací panel, nebo ho znovu načte, pokud je už zobrazený",
			identify: "Identifikovat",
			identifying: "Probíhá identifikace…",
			view: "Zobrazit a ovládat",
			viewOnly: "Zobrazit",
			reboot: "Restartovat",
			rebootNow: "Restartovat nyní",
			cancel: "Zrušit",
			failed: "Spojení s panelem {panel} se nezdařilo. Nic se nezměnilo.",
			whyOffline: "Ovládací prvky budou dostupné, až se panel znovu připojí.",
			whyRestarting: "Ovládací prvky budou dostupné, až panel znovu naběhne.",
			whyNoSession: "Ovládací prvky budou dostupné, až se panel připojí k Panel Assistant.",
			refresh: "↻ Obnovit",
			close: "Zavřít",
			back: "← Zpět",
			launcher: "Domovská obrazovka",
			androidSettings: "Nastavení Androidu",
			capturing: "Pořizuje se snímek obrazovky…",
			tapHint: "Kliknutím na snímek klepnete na odpovídající místo na panelu.",
			viewOnlyHint: "Tento panel může zobrazit snímek obrazovky, ale nepřijímá vzdálená klepnutí.",
			shotFailed: "Panel neposlal snímek obrazovky. Zkuste použít Obnovit.",
			sendingTap: "Odesílá se klepnutí…",
			tapDone: "Klepnutí odesláno. Snímek obrazovky byl aktualizován.",
			tapUnknown: "Výsledek klepnutí není známý. Pořizuje se snímek obrazovky…",
			tapUnknownDone: "Výsledek klepnutí není známý. Zobrazený snímek zachycuje aktuální stav obrazovky panelu.",
			sending: "Odesílá se…",
			sentShort: "Odesláno.",
			sent: "Odesláno. Pořizuje se snímek obrazovky…",
			sentDone: "Odesláno. Snímek obrazovky byl aktualizován.",
			commandFailed: "Panel příkaz neprovedl. Nic se nezměnilo."
		}
	},
	de: {
		sidebar: {
			reportOpen: "An den Entwickler senden",
			reportDisclosure: "Beim Senden werden Angaben zum Panel und vorhandene neuere Warnungen des Panels über einen privaten Supportdienst an den Entwickler übermittelt.",
			reportPreview: "Berichtsvorschau",
			reportCopy: "Bericht kopieren",
			reportReference: "Berichtsreferenz",
			reportCopyReference: "Referenz kopieren",
			reportClose: "Schließen",
			reportSend: "Senden",
			reportLoading: "Bericht wird vorbereitet…",
			reportSending: "Bericht wird gesendet…",
			reportSent: "Bericht wurde gesendet.",
			reportRefresh: "Der Bericht ist nicht mehr verfügbar. Schließe diesen Dialog und öffne ihn erneut, um den Bericht zu aktualisieren.",
			reportLoadFailed: "Der Bericht konnte nicht vorbereitet werden. Schließe diesen Dialog und öffne ihn erneut, um es noch einmal zu versuchen.",
			reportSendFailed: "Der Bericht konnte nicht gesendet werden. Wähle „Senden“, um es erneut zu versuchen.",
			reportCopied: "In die Zwischenablage kopiert.",
			reportSelected: "Der Text ist markiert. Verwende den Kopierbefehl deines Geräts.",
			title: "Panel Assistant",
			versionLabel: "{version} Build {build}",
			menu: "Navigation öffnen",
			choosePanel: "Panel",
			more: "Weitere Optionen",
			addPanel: "Panel hinzufügen",
			integrationSettings: "Integrationseinstellungen",
			device: "Home Assistant-Gerät dieses Panels",
			showDevice: "Gerät anzeigen",
			github: "GitHub",
			unreachable: "nicht erreichbar",
			connectionDetails: "Verbindungsdetails",
			connectionPoll: "Letzte erfolgreiche Erreichbarkeitsprüfung: {time} ({age}).",
			connectionNoPoll: "Es wurde keine erfolgreiche Erreichbarkeitsprüfung erfasst.",
			connectionSessionUp: "Das Panel hat eine aktive Sitzung mit Home Assistant.",
			connectionSessionDown: "Das Panel hat keine aktive Sitzung mit Home Assistant.",
			connectionAttempt: "Home Assistant hat {address} geprüft: {outcome}.",
			connectionNoAttempt: "Für die aktuelle Adresse wurde keine direkte Erreichbarkeitsprüfung erfasst.",
			connectionSeconds: "vor {count} Sek.",
			connectionMinutes: "vor {count} Min.",
			connectionHours: "vor {count} Std.",
			connectionDays: "vor {count} Tg.",
			connectionTimeout: "Zeitüberschreitung bei der Erreichbarkeitsprüfung",
			connectionRefused: "Verbindung abgelehnt",
			connectionTls: "sichere Verbindung fehlgeschlagen",
			connectionDns: "Adresse konnte nicht aufgelöst werden",
			connectionInvalid: "ungültige Antwort auf die Erreichbarkeitsprüfung",
			connectionIdentity: "das antwortende Gerät stimmt nicht mit diesem Panel überein",
			connectionFailed: "Erreichbarkeitsprüfung fehlgeschlagen",
			connectionAnswered: "das Panel hat auf die Erreichbarkeitsprüfung geantwortet",
			restarting: "Neustart ({reason})",
			restartingNext: "Dieses Panel wird automatisch wieder angezeigt. Du musst die Seite nicht aktualisieren.",
			not_loaded: "nicht geladen",
			opening: "{panel} wird geöffnet…",
			loadingHint: "Einen Moment bitte",
			empty: "Es sind noch keine Panels verbunden.",
			failed: "Das Panel konnte nicht geöffnet werden. In Kürze wird es erneut versucht.",
			admin: "Diese Seite muss von einem Administrator geöffnet werden.",
			unreachableBody: "Home Assistant kann dieses Panel gerade nicht erreichen.",
			notLoadedBody: "Dieses Panel ist in Home Assistant nicht geladen.",
			closed: "Dieses Panel wurde geschlossen.",
			frameTitle: "Panel-Oberfläche",
			picklesStory: "Der Panda Pickles ist ausgebüxt und richtet Chaos an. Er ist langsam und stur, deshalb kann es einen Moment dauern, ihn zurückzuholen.",
			unreachableNext: "Prüfe, ob das Panel eingeschaltet und mit deinem Netzwerk verbunden ist.",
			notLoadedNext: "Öffne die Integrationseinstellungen, um die Verbindung dieses Panels zu prüfen.",
			failedNext: "Warte einen Moment, während wir es erneut versuchen, oder wähle ein anderes Panel.",
			closedNext: "Wähle ein anderes Panel oder warte, bis sich dieses Panel wieder verbindet.",
			pillOpening: "Wird geöffnet",
			pillUnreachable: "Nicht erreichbar",
			pillNotLoaded: "Nicht geladen",
			pillRetrying: "Neuer Versuch",
			pillClosed: "Geschlossen"
		},
		updateIndicator: {
			updateStatus: "Panel Assistant-Updates",
			updatePrereleaseOn: "Vorabversionen sind aktiviert.",
			updatePrereleaseOff: "Vorabversionen sind deaktiviert.",
			updatePrereleaseDisabled: "Öffne auf der HACS-Geräteseite unter Deaktivierte Entitäten den Eintrag Vorabversion. Schalte in den Einstellungen dieses Eintrags die Option Aktiviert ein und wähle Aktualisieren. Schalte anschließend Vorabversion ein, sobald der Schalter angezeigt wird.",
			updatePrereleaseUnknown: "Der Status für Vorabversionen ist nicht verfügbar.",
			updateOpenStore: "Store-Einstellungen öffnen",
			updateOpenHacsDevice: "HACS-Gerät öffnen",
			updateAvailable: "Panel Assistant {version} ist verfügbar",
			updateInstalling: "Panel Assistant {version} wird installiert…",
			updateCurrent: "Installiert ist {version}.",
			updateNotes: "Versionshinweise",
			updateInstall: "Installieren…",
			updateRestartTitle: "Home Assistant neu starten, um das Update abzuschließen",
			updateRestartDetail: "{installed} ist installiert. Bis zum Neustart von Home Assistant läuft weiterhin {loaded}.",
			updateRestart: "Neu starten…",
			updateRestartConfirm: "Home Assistant jetzt neu starten? Während des Neustarts ist es nicht verfügbar.",
			updateRestartNow: "Neu starten",
			updateCancel: "Abbrechen",
			updateRestartFailed: "Home Assistant konnte nicht neu gestartet werden: {error}"
		},
		haInstall: {
			title: "Panel Assistant auf einem Panel installieren",
			introduction: "Verbinde das Panel über ein USB-Kabel mit diesem Computer. Ein neues Fenster findet es und installiert die App.",
			release: "Version",
			loading: "Versionen werden geladen…",
			catalogError: "Die Versionsliste konnte nicht geladen werden.",
			empty: "Es sind noch keine Versionen verfügbar. Versuche es später erneut.",
			choose: "Empfohlene Version",
			otherVersions: "Andere Version wählen",
			testing: "Testversion",
			devBuild: "Dev",
			retry: "Erneut versuchen",
			start: "Weiter",
			cancel: "Abbrechen",
			ready: "",
			unavailable: "Das Installationsprogramm ist nicht verfügbar. Aktualisiere Panel Assistant und versuche es erneut.",
			admin: "Bitte einen Home Assistant-Administrator, Panels zu installieren.",
			waiting: "Fahre im neuen Fenster fort.",
			preparing: "Die App wird vorbereitet…",
			downloading: "Die App wird vorbereitet…",
			verifying: "Die App wird vorbereitet…",
			verified: "Fahre im neuen Fenster fort.",
			installed: "Panel Assistant ist installiert. Schließe die Einrichtung des Panels in dem Fenster ab, das du für die Installation geöffnet hast, und schließe dann diesen Tab.",
			cancelled: "Abgebrochen.",
			popup_blocked: "Dein Browser hat das neue Fenster blockiert. Erlaube Pop-ups für diese Seite und drücke dann „Weiter“.",
			invalid_request: "Wähle zuerst eine Version.",
			failed: "Das hat nicht geklappt. Drücke „Weiter“, um es erneut zu versuchen."
		},
		installer: {
			title: "Dein Panel einrichten",
			preparing: "Die App wird vorbereitet…",
			preparingSlow: "Die App wird noch vorbereitet. Lass den Home Assistant-Tab geöffnet.",
			connectHeading: "Dein Panel verbinden",
			connectBody: "Verbinde das Panel über ein USB-Kabel mit diesem Computer und drücke dann „Mein Panel finden“.",
			usbDebugging: "USB-Debugging muss in den Entwicklereinstellungen des Panels aktiviert sein.",
			usbDebuggingHelp: "So schaltest du es ein",
			connect: "Mein Panel finden",
			allowHeading: "Diesen Computer zulassen",
			allowBody: "Setze auf dem Panel das Häkchen bei „Von diesem Computer immer zulassen“ und tippe auf „Zulassen“, damit Panel Assistant es später ohne Kabel aktualisieren kann.",
			checkingPanel: "Dein Panel wird geprüft…",
			confirmHeading: "Bereit zur Installation",
			confirmBody: "Die App wird installiert und als Startbildschirm deines Panels eingerichtet. Panel Assistant entfernt oder deaktiviert deine anderen Apps nicht.",
			install: "Installieren",
			restartedDifferentVersion: "Ein früherer Installationsversuch verwendete eine andere Version. Dieser Versuch wird nicht weiterverwendet.",
			alreadyInstalledHeading: "Bereits installiert",
			alreadyInstalledBody: "Diese Version ist bereits auf deinem Panel. Fahre fort, um die Einrichtung abzuschließen; es wird nichts kopiert oder neu installiert.",
			continueSetup: "Weiter",
			progressHeading: "Installation läuft",
			stepCopying: "Die App wird auf dein Panel kopiert…",
			stepFinishingCopy: "Der Kopiervorgang wird abgeschlossen…",
			stepInstalling: "Installation läuft…",
			stepStarting: "Die App wird gestartet…",
			stepPermissions: "Die App erhält alles, was sie zum Ausführen braucht…",
			stepOpening: "Die Einrichtung deines Panels wird geöffnet…",
			stepWebView: "Die Browser-Engine des Panels wird aktualisiert…",
			stepWebViewUpdated: "Die Browser-Engine des Panels ist auf dem neuesten Stand.",
			stepWebViewKept: "Die Browser-Engine des Panels wurde unverändert beibehalten.",
			keepConnected: "Lass das Kabel angeschlossen, bis der Vorgang abgeschlossen ist.",
			doneHeading: "Installiert",
			doneOpening: "Du wirst zur Einrichtung deines Panels weitergeleitet…",
			doneManual: "Schließe die Einrichtung auf dem Bildschirm des Panels ab.",
			openSetup: "Panel-Einrichtung öffnen",
			errorHeading: "Das hat nicht geklappt",
			tryAgain: "Erneut versuchen",
			backToHa: "Zurück zu Home Assistant",
			details: "Details für den Support",
			unsupported: "Dieser Browser kann nicht mit USB-Geräten kommunizieren. Öffne diese Seite auf einem Computer in Chrome oder Edge.",
			handoffFailure: "Die App konnte nicht von Home Assistant abgerufen werden. Gehe zurück zu Home Assistant und beginne erneut.",
			noSelection: "Es wurde kein Panel ausgewählt. Drücke „Mein Panel finden“ und wähle es aus der Liste oder versuche ein anderes Kabel: Manche Kabel versorgen das Panel mit Strom, übertragen aber keine Daten.",
			connectionTimeout: "Das Panel hat nicht geantwortet. Prüfe, ob das Kabel fest sitzt, oder tausche es aus: Ein Kabel kann das Panel mit Strom versorgen, ohne Daten zu übertragen.",
			disconnected: "Die Verbindung zum Panel wurde getrennt. Schließe es wieder an, warte, bis es gestartet ist, und drücke dann „Erneut versuchen“.",
			cancelled: "Abgebrochen.",
			pageClosed: "Die Seite wurde geschlossen.",
			progress: "Fortschritt",
			installProgress: "Installationsfortschritt",
			licenses: "Lizenzen von Drittanbietern",
			doneAnotherHomeAssistant: "Dieses Panel ist bei einem anderen Home Assistant angemeldet. Ändere Home Assistant und melde dich auf dem Panel an, um es hier zu verbinden.",
			reconnectedHeading: "Panel Assistant erreicht dieses Panel wieder",
			reconnectedBody: "Die App ist bereits auf diesem Panel, daher wurde nichts installiert. Home Assistant kann es jetzt über dein Netzwerk aktualisieren."
		},
		errors: {
			installErrorGeneric: "Etwas ist schiefgegangen. Lass das Panel angeschlossen und drücke „Erneut versuchen“.",
			installErrorUsbBusy: "Eine andere App verwendet die USB-Verbindung. Schließe andere Apps, die die USB-Verbindung des Panels verwenden, und drücke dann „Erneut versuchen“.",
			installErrorBusy: "Das Panel ist mit einer anderen Installation beschäftigt. Warte eine Minute und versuche es dann erneut.",
			installErrorStorage: "Dieser Browser konnte den Fortschritt nicht speichern. Erlaube dieser Website, Daten zu speichern, und versuche es erneut.",
			installErrorTarget: "Ein anderes Panel wurde angeschlossen. Schließe dasselbe Panel an und versuche es erneut.",
			installErrorArtifact: "Die heruntergeladene App konnte nicht geprüft werden. Gehe zurück zu Home Assistant und beginne erneut.",
			installErrorNotClean: "Die App ist bereits auf diesem Panel. Aktualisiere sie über Home Assistant.",
			installErrorIncompatible: "Dieses Panel kann diese Version der App nicht ausführen.",
			installErrorConnection: "Die Verbindung zum Panel wurde unterbrochen. Lass es angeschlossen und drücke „Erneut versuchen“.",
			installErrorHealth: "Die App ist installiert, aber noch nicht gestartet. Warte einen Moment und versuche es dann erneut.",
			installErrorPermissions: "Die App ist installiert, aber ihre Berechtigungen konnten nicht bestätigt werden. Ein erneuter Versuch ist sicher: Lass das Panel angeschlossen und drücke „Erneut versuchen“."
		},
		journey: {
			version: "Version",
			connect: "Verbinden",
			install: "Installieren",
			setup: "Einrichten"
		},
		sidebarReason: {
			update: "Aktualisierung",
			settings: "Einstellungen",
			recovery: "Wiederherstellung",
			reboot: "Systemneustart"
		},
		support: {
			stopped: "Gestoppt",
			cause: "Ursache",
			failedCheck: "Fehlgeschlagene Prüfung",
			error: "Fehler",
			release: "Version",
			panel: "Panel",
			copied: "Kopiert",
			savedProgress: "Gespeicherter Fortschritt",
			earlierCopy: "Frühere Kopie",
			stagedCopy: "Bereitgestellte Kopie",
			setAside: "Zurückgestellt",
			alreadyInstalled: "Bereits installiert",
			permissions: "Berechtigungen",
			setupAddress: "Einrichtungsadresse",
			setupHandover: "Übergabe an die Einrichtung",
			displaySizing: "Anzeige- und Textgröße",
			networkAdb: "ADB über das Netzwerk",
			copiedDetail: "{bytes} Bytes gesendet; Bestätigung des Panels ausstehend",
			none: "keine",
			setupMissing: "nicht gefunden; Einrichtung wird auf dem Panel fortgesetzt",
			webview: "WebView"
		},
		allPanels: {
			menu: "Menü",
			allPanels: "Alle Panels",
			panelsGroup: "Panels",
			tabOverview: "Übersicht",
			tabSettings: "Einstellungen",
			tabLogs: "Protokolle",
			logsCard: "Panel-Protokolle",
			logsCardHelp: "Ein gemeinsames Ziel und eine gemeinsame Protokollstufe für alle Panels, auch für später hinzugefügte Panels. Steht das Ziel auf „Aus“, zeigt der Tab „Protokolle“ nur dann neue Zeilen live an, wenn er geöffnet ist.",
			logsHelp: "Über Panelprotokolle",
			close: "Schließen",
			descDestination: "Wohin jedes Panel seine Protokolle sendet.",
			descHost: "Name oder Adresse des Syslog-Servers oder die vollständige HTTP-URL.",
			descPort: "Syslog-Port auf diesem Server.",
			descAlso: "Auch eine Kopie in Home Assistant aufbewahren.",
			descAppLevel: "Niedrigster Schweregrad der gesendeten App-Meldungen.",
			descSystemLevel: "Niedrigster Schweregrad der gesendeten Android-Meldungen.",
			destination: "Ziel",
			destinationOff: "Aus",
			destinationHomeAssistant: "Home Assistant-Protokoll",
			destinationUdp: "Syslog (UDP)",
			destinationTcp: "Syslog (TCP)",
			destinationHttp: "HTTP",
			destinationSaved: "{endpoint} ({protocol}), auf dem Panel „{panel}“ gespeichert",
			host: "Host oder HTTP-URL",
			port: "Port",
			alsoHomeAssistant: "Auch in das Home Assistant-Protokoll schreiben",
			appLevel: "Protokollstufe der App",
			systemLevel: "Protokollstufe des Systems",
			levelOff: "Aus",
			levelVerbose: "Ausführlich",
			levelDebug: "Debug",
			levelInfo: "Info",
			levelWarning: "Warnung",
			levelError: "Fehler",
			levelFatal: "Fatal",
			saving: "Speichern…",
			saved: "Gespeichert. Panels, die Protokolle senden, verbinden sich erneut, um die neue Einstellung zu übernehmen.",
			errorHost: "Gib einen Host oder eine HTTP-URL ein.",
			errorSaved: "Dieses gespeicherte Ziel ist nicht mehr verfügbar. Wähle ein anderes.",
			errorInvalid: "Prüfe Host, URL und Port.",
			errorFailed: "Panel Assistant hat die Einstellung nicht gespeichert. Versuche es erneut.",
			filterPanel: "Panel",
			filterSource: "Quelle",
			filterPriority: "Mindeststufe",
			sourceAll: "Alle Quellen",
			sourceApp: "App",
			sourceSystem: "System",
			sourceConsole: "Browserkonsole",
			logsOff: "Steht das Protokollziel auf „Aus“, zeigt dieser Tab nur dann neue Zeilen live an, wenn er geöffnet ist. Wähle in den Einstellungen ein Ziel, um sie zu behalten.",
			logsNotConnected: "{panel} ist nicht verbunden und sendet daher derzeit keine Protokolle.",
			logsNotOffered: "Auf dem Panel „{panel}“ läuft eine App, die ihre Protokolle nicht an Panel Assistant sendet.",
			openSettings: "In den Einstellungen ändern",
			logsHint: "Zeilen, die Panel Assistant seit dem Start von Home Assistant von jedem Panel empfangen hat, neueste zuerst, bis zu 500 pro Panel. Sie werden nicht gespeichert.",
			logsEmpty: "Noch keine Protokollzeilen. Neue Zeilen erscheinen hier, sobald die Panels sie senden.",
			tabEntities: "Entitätsfilter",
			tabProfiles: "Profile",
			tabBackups: "Sicherungen",
			pause: "Pausieren",
			resume: "Fortsetzen",
			clear: "Leeren",
			follow: "Neue Zeilen verfolgen",
			filterText: "Zeilen filtern",
			searchCard: "Panels, die andere Apps kennen",
			searchLabel: "Nach dem Start von Home Assistant danach suchen",
			descSearch: "Panel Assistant prüft einmalig, 15 Minuten nach dem Start von Home Assistant und nur während dessen Leerlauf, die Geräte, die Fully Kiosk, Shelly, ESPHome und die Home Assistant Companion-App kennen, und bietet die darunter gefundenen Panels unter Entdeckt an. Bereits hinzugefügte Adressen werden nicht kontaktiert. Beim Öffnen von Integration hinzufügen wird immer danach gesucht.",
			searchSaved: "Gespeichert.",
			descriptions: "Beschreibungen",
			gesturesCard: "Gesten",
			gestureAbout: "Info zu „{gesture}“",
			gestureNothing: "Nichts",
			gestureAdd: "Geste hinzufügen",
			gestureAddDesc: "Edges, two fingers, held corners and the wave. One-finger swipes and taps stay with the dashboard's cards. Fixed on every panel: bottom edge swipe up (navigation bar), seven taps top-left (unlock) and touch to wake.",
			gestureChoose: "Auswählen…",
			gestureRunsInHa: "Wird in Home Assistant mit dem Namen und dem Bereich dieses Panels ausgeführt.",
			gestureHelpHa: "Skripte, Automatisierungen, Bereichsaktionen und das Gestenereignis werden in Home Assistant mit dem Namen und dem Bereich des Panels sowie der Geste ausgeführt. So funktioniert dieselbe Auswahl in jedem Raum.",
			gestureDiffers: "Abweichend",
			gestureDiffersLine: "{panel}: {action}.",
			gestureReset: "Zurücksetzen",
			gestureResetLabel: "„{gesture}“ für {panel} auf den Wert aus „Alle Panels“ zurücksetzen",
			gestureSaved: "Gespeichert. Verbundene Panels übernehmen die Einstellung sofort, die anderen bei der nächsten Verbindung.",
			gestureResetDone: "Zurückgesetzt. Für dieses Panel gilt wieder die Einstellung unter „Alle Panels“.",
			gestureErrorPanel: "Dieses Panel ist nicht verbunden. Seine eigene Einstellung kann daher gerade nicht zurückgesetzt werden.",
			gestureErrorRefused: "Das Panel hat seine eigene Einstellung nicht zurückgesetzt. Versuche es erneut.",
			gestureTriggerEdgeTop: "Vom oberen Rand nach unten ziehen",
			gestureDescEdgeTop: "Höchstens 24 dp vom oberen Rand entfernt ansetzen und nach unten ziehen.",
			gestureTriggerEdgeLeft: "Vom linken Rand nach innen wischen",
			gestureDescEdgeLeft: "Mit einem Finger vom linken Rand aus wischen.",
			gestureTriggerEdgeRight: "Vom rechten Rand nach innen wischen",
			gestureDescEdgeRight: "Mit einem Finger vom rechten Rand aus wischen.",
			gestureTriggerTwoLeft: "Mit zwei Fingern nach links wischen",
			gestureDescTwoLeft: "An beliebiger Stelle auf dem Dashboard.",
			gestureTriggerTwoRight: "Mit zwei Fingern nach rechts wischen",
			gestureDescTwoRight: "An beliebiger Stelle auf dem Dashboard.",
			gestureTriggerTwoUp: "Mit zwei Fingern nach oben wischen",
			gestureDescTwoUp: "An beliebiger Stelle auf dem Dashboard.",
			gestureTriggerTwoDown: "Mit zwei Fingern nach unten wischen",
			gestureDescTwoDown: "An beliebiger Stelle auf dem Dashboard.",
			gestureTriggerTwoDoubleTap: "Mit zwei Fingern doppelt tippen",
			gestureDescTwoDoubleTap: "An beliebiger Stelle auf dem Dashboard.",
			gestureTriggerHoldTopLeft: "Obere linke Ecke gedrückt halten",
			gestureDescHoldTopLeft: "Etwa eine Sekunde. Wenn du hier siebenmal schnell hintereinander tippst, wird die Dashboard-Sperre wie bisher aufgehoben.",
			gestureTriggerHoldTopRight: "Obere rechte Ecke gedrückt halten",
			gestureDescHoldTopRight: "Etwa eine Sekunde.",
			gestureTriggerHoldBottomLeft: "Untere linke Ecke gedrückt halten",
			gestureDescHoldBottomLeft: "Etwa eine Sekunde.",
			gestureTriggerHoldBottomRight: "Untere rechte Ecke gedrückt halten",
			gestureDescHoldBottomRight: "Etwa eine Sekunde.",
			gestureTriggerWave: "Handbewegung bei ausgeschaltetem Bildschirm",
			gestureDescWave: "Bei ausgeschaltetem Bildschirm die Hand über das Panel bewegen. Nur bei Panels mit Näherungssensor.",
			gestureGroupNavigation: "Navigation",
			gestureGroupDashboards: "Dashboards",
			gestureGroupScreen: "Bildschirm",
			gestureGroupPanel: "Panel",
			gestureGroupCameras: "Kameras",
			gestureGroupAssist: "Assist",
			gestureGroupScripts: "Skripte",
			gestureGroupAutomations: "Automatisierungen",
			gestureGroupArea: "Bereich dieses Panels",
			gestureGroupHomeAssistant: "Home Assistant",
			gestureGroupMedia: "Medien",
			gestureTargetDashboards: "{name} öffnen",
			gestureTargetCameras: "{name} anzeigen",
			gestureTargetScripts: "{name} ausführen",
			gestureTargetAutomations: "{name} auslösen",
			gestureActionBack: "Zurück",
			gestureActionNextView: "Nächste Ansicht",
			gestureActionPreviousView: "Vorherige Ansicht",
			gestureActionDefaultDashboard: "Standard-Dashboard",
			gestureActionReload: "Seite neu laden",
			gestureActionSearch: "Schnellsuche",
			gestureActionWake: "Bildschirm einschalten",
			gestureActionScreenOff: "Bildschirm ausschalten",
			gestureActionScreensaver: "Bildschirmschoner starten oder beenden",
			gestureActionBrightnessUp: "Helligkeit erhöhen",
			gestureActionBrightnessDown: "Helligkeit verringern",
			gestureActionNavbar: "Navigationsleiste anzeigen",
			gestureActionSettings: "Panel-Einstellungen öffnen",
			gestureActionLauncher: "App-Übersicht",
			gestureActionLock: "Dashboard sperren oder entsperren",
			gestureActionGuide: "Gestenübersicht anzeigen",
			gestureActionAssist: "Assist starten",
			gestureActionAssistStop: "Assist beenden",
			gestureActionAreaLightsOff: "Licht im Bereich ausschalten",
			gestureActionAreaLightsOn: "Licht im Bereich einschalten",
			gestureActionEvent: "Gestenereignis senden",
			gestureActionPlayPause: "Medien dieses Panels wiedergeben oder pausieren"
		},
		entityFilter: /* @__PURE__ */ JSON.parse("{\"liveUnavailable\":\"Live-Aktualisierungen sind nicht verfügbar. Angezeigte Daten können veraltet sein. Zum erneuten Verbinden neu laden.\",\"prototype\":\"Development\",\"notice\":\"v1.1 development. Each manual choice is stored in the authoritative dashboard document immediately. Stored choices do not change panel entity filters. Earlier preview choices are not imported.\",\"about\":\"Über gespeicherte Auswahlen\",\"details\":\"Dashboard-Details\",\"title\":\"Serverseitiger Entitätsfilter\",\"dashboard\":\"Dashboard\",\"findings\":\"Analysebefunde\",\"findingsHelp\":\"„Zur Kenntnis nehmen“ vermerkt die Prüfung dieses Befundtyps in dieser Ansicht. „Genehmigen“ speichert die endliche Liste der vom Selektor erfassten Entitäten in den Dashboard-Daten. „Zurücksetzen“ entfernt den Prüfvermerk und die Genehmigung dieses Selektors. Die Entitätsfilter der Panels bleiben unverändert.\",\"noFindings\":\"Diese Analyse hat keine Befunde ergeben. Das belegt keine vollständige Abdeckung der Entitäten, die ein Dashboard möglicherweise abfragt.\",\"entities\":\"Entitäten\",\"search\":\"Diese Seite durchsuchen\",\"entityId\":\"Entitäts-ID\",\"addPin\":\"Entität anheften\",\"entitiesHelp\":\"Jede Modusänderung wird sofort gespeichert. „Automatisch“ hebt eine manuelle Aufnahme oder einen Ausschluss auf. „Angeheftet“ speichert eine Aufnahme, „Ausgeschlossen“ einen Ausschluss. Setze bei mehreren Entitäten ein Häkchen, um sie in einem einzigen Vorgang zu ändern. Die Auswahl bleibt beim Seitenwechsel erhalten. Du kannst jede Home Assistant bekannte Entitäts-ID anheften, auch wenn die Entität gerade keinen Zustand hat. Die Suche filtert nur diese Seite.\",\"noEntities\":\"Keine passenden Entitäten.\",\"previous\":\"Zurück\",\"next\":\"Weiter\",\"automatic\":\"Automatisch\",\"pinned\":\"Angeheftet\",\"excluded\":\"Ausgeschlossen\",\"invalidEntity\":\"Gib eine kleingeschriebene Entitäts-ID wie light.kitchen mit höchstens 255 Zeichen ein.\",\"conflict\":\"Die gespeicherten Auswahlen wurden an anderer Stelle geändert. Lade das Dashboard neu, bevor du erneut eine Aktion auswählst.\",\"unknownDashboard\":\"Dieses Dashboard ist nicht mehr verfügbar. Lade die Dashboard-Liste neu.\",\"confirmationRequired\":\"Ein Ausschluss erfordert eine aktuelle Dashboard-Analyse. Wenn das Dashboard auf die Entität verweist, ist auch eine aktuelle Bestätigung des Ausschlusses erforderlich. Lade die Daten neu, bevor du es erneut versuchst.\",\"unavailable\":\"Die aktuelle Dashboard-Analyse ist nicht verfügbar. Ausschlüsse und Selektorgenehmigungen können nicht gespeichert werden. Lade die Daten neu, um die verfügbaren Informationen zu aktualisieren.\",\"invalidEdit\":\"Panel Assistant hat das Speichern dieser Auswahl abgelehnt. Prüfe sie und versuche es erneut.\",\"failed\":\"Panel Assistant konnte diese Anfrage nicht abschließen. Lade die Daten neu, bevor du es erneut versuchst.\",\"excludeConfirm\":\"Das gespeicherte Dashboard verweist auf {entity}. Einen Ausschluss für diese Entität speichern? Die Entitätsfilter der Panels bleiben unverändert.\",\"loading\":\"Gespeicherte Dashboard-Daten werden geladen…\",\"noDashboards\":\"Keine Dashboards verfügbar.\",\"saving\":\"Auswahl wird gespeichert…\",\"saved\":\"Manuelle Auswahl gespeichert. Die Entitätsfilter der Panels sind unverändert.\",\"configReference\":\"Dashboard-Verweis\",\"candidate\":\"Kandidat\",\"manual\":\"Gespeicherte manuelle Auswahl\",\"modeFor\":\"Modus für {entity}\",\"page\":\"{first}–{last} von {total}\",\"summary\":\"Dashboard-Verweise: {static} · Kandidaten: {candidates} · gespeicherte Anheftungen: {pins} · gespeicherte Ausschlüsse: {exclusions}\",\"analyzedAt\":\"Analysiert: {time} · Revision {revision}\",\"notAnalyzed\":\"Dieses Dashboard wurde noch nicht analysiert.\",\"findingSource\":\"Ansicht: {view} · {source}\",\"findingSize\":\"Größe: {size}\",\"findingLimit\":\"Größe: {size} · Grenze: {limit}\",\"reload\":\"Neu laden\",\"snapshotChanged\":\"Die Dashboard-Daten haben sich beim Blättern geändert. Lade sie neu, bevor du fortfährst.\",\"staleIncarnation\":\"Dieses Dashboard wurde ersetzt. Lade die Daten neu, bevor du erneut eine Aktion auswählst.\",\"unknownEntity\":\"Home Assistant kennt diese Entitäts-ID nicht. „Angeheftet“ und „Ausgeschlossen“ setzen einen aktuellen Zustand oder einen Eintrag in der Entitätsregistrierung voraus.\",\"storageError\":\"Panel Assistant konnte das Speichern nicht bestätigen. Lade die Daten neu und prüfe die gespeicherten Auswahlen.\",\"unauthorized\":\"Administratorzugriff ist erforderlich. Lade die Daten neu, sobald du wieder Zugriff hast.\",\"observed\":\"Beobachtet\",\"refreshed\":\"Gespeicherte Dashboard-Daten wurden neu geladen. Die Entitätsfilter der Panels sind unverändert.\",\"findingAcknowledge\":\"Zur Kenntnis nehmen\",\"findingAccept\":\"Genehmigen\",\"findingRestore\":\"Zurücksetzen\",\"findingAcknowledged\":\"Zur Kenntnis genommen\",\"findingAccepted\":\"Genehmigt\",\"findingStale\":\"Genehmigung nicht mehr aktuell\",\"findingAbsent\":\"Nicht mehr vorhanden\",\"findingPending\":\"Keine gespeicherte Entscheidung\",\"findingAcceptConfirm\":\"Die Genehmigung der vom Selektor erfassten Entitäten speichern (Anzahl: {size}, {source})? Dadurch ändern sich die gespeicherten Dashboard-Daten. Die Entitätsfilter der Panels bleiben unverändert.\",\"findingSaved\":\"Entscheidung zum Befund gespeichert. Die Entitätsfilter der Panels sind unverändert.\",\"findingChanged\":\"Dieser Befund hat sich geändert oder ist nicht mehr verfügbar. Lade die Daten neu, bevor du erneut eine Aktion auswählst.\",\"findingNotAcceptable\":\"Dieser Befund kann nicht genehmigt werden. Lade die Daten neu, um die aktuelle Analyse zu prüfen.\",\"findingConfirmationRequired\":\"Die Genehmigung erfordert eine aktuelle Dashboard-Analyse und eine dazu passende Bestätigung. Lade die Daten neu, bevor du es erneut versuchst.\",\"retiredTitle\":\"Archivierte Dashboards\",\"retiredLoad\":\"Katalog archivierter Dokumente laden\",\"retiredHelp\":\"Sieh dir frühere Anheftungen an. Wenn du sie übernimmst, werden sie zum aktuellen Dokument desselben Dashboards hinzugefügt. Aktuelle Ausschlüsse haben weiterhin Vorrang. Archivierte Ausschlüsse und Entscheidungen zu Analysebefunden werden nicht kopiert. Die Entitätsfilter der Panels bleiben unverändert.\",\"retiredEmpty\":\"Keine archivierten Dokumente.\",\"retiredInspect\":\"Anheftungen ansehen\",\"retiredAt\":\"Archiviert: {time} · Instanz {incarnation}\",\"retiredCounts\":\"Archivierte Anheftungen: {pins} · archivierte Ausschlüsse: {exclusions}\",\"retiredNoPins\":\"Dieses archivierte Dokument enthält keine Anheftungen.\",\"retiredAdopt\":\"Archivierte Anheftungen übernehmen\",\"retiredTargetRequired\":\"Wähle das aktuelle Dokument dieses Dashboards aus, um seine archivierten Anheftungen zu übernehmen.\",\"retiredConfirm\":\"Alle archivierten Anheftungen ({pins}) aus {dashboard} (Instanz {incarnation}) in das aktuelle Dokument übernehmen? Aktuelle Ausschlüsse haben weiterhin Vorrang. Archivierte Ausschlüsse und Entscheidungen zu Analysebefunden werden nicht kopiert. Die Entitätsfilter der Panels bleiben unverändert.\",\"retiredSaved\":\"Anheftungen gespeichert: {added} · bereits angeheftet: {already} · wegen aktueller Ausschlüsse übersprungen: {skipped}. Die Entitätsfilter der Panels sind unverändert.\",\"retiredNotFound\":\"Dieses archivierte Dokument ist nicht mehr verfügbar. Lade die archivierten Dokumente neu.\",\"retirementPending\":\"Die Archivierung ist noch nicht abgeschlossen. Anheftungen können noch nicht übernommen werden. Lade die Daten nach Abschluss der Archivierung neu.\",\"retiredInvalid\":\"Dieses archivierte Dokument konnte nicht validiert werden. Seine Anheftungen können nicht übernommen werden.\",\"retiredAttribution\":\"Frühere Auswahl „{mode}“ · {actor} · {time}\",\"activateExclusion\":\"Ausschluss aktivieren\",\"inactiveLabel\":\"Inaktiver Ausschluss · {reason} · {time}\",\"inactiveUnknown\":\"Inaktiver Ausschluss · Details nicht verfügbar\",\"inactivePanelConflict\":\"Konflikt mit einem Panel\",\"inactivePreviouslyServed\":\"Das Panel wurde bereits vom Server versorgt\",\"inactiveUnverifiedImport\":\"Importierter Ausschluss muss geprüft werden\",\"inactiveConfirm\":\"Den inaktiven Ausschluss für {entity} in {dashboard} aktivieren? Früherer Grund: {reason} · {time}. {impact} Die Aktivierung entfernt eine etwaige aktuelle Anheftung dieser Entität. Ein aktiver Ausschluss wird gespeichert. Die Entitätsfilter der Panels bleiben unverändert.\",\"inactiveStaticImpact\":\"Die aktuelle Dashboard-Konfiguration verweist auf diese Entität. Durch die Aktivierung wird dieser Verweis aus den gespeicherten Dashboard-Daten ausgeschlossen.\",\"inactiveSaved\":\"Ausschluss aktiviert und gespeichert. Die Entitätsfilter der Panels sind unverändert.\",\"inactiveChanged\":\"Dieser inaktive Ausschluss hat sich geändert oder ist nicht mehr verfügbar. Lade die Daten vor der Aktivierung neu.\",\"inactiveConfirmationRequired\":\"Die Aktivierung erfordert den aktuellen gespeicherten inaktiven Ausschlusswunsch und eine Bestätigung für das Dashboard. Lade die Daten neu, bevor du es erneut versuchst.\",\"inactiveCount\":\"Inaktive Ausschlüsse: {count}\",\"retiredRemove\":\"Archivierten Eintrag löschen\",\"retiredRemoveHelp\":\"Löscht diesen archivierten Eintrag dauerhaft. Das aktuelle Dashboard und die Entitätsfilter der Panels bleiben unverändert.\",\"retiredRemoveConfirm\":\"Den archivierten Eintrag für {dashboard} (Instanz {incarnation}) dauerhaft löschen? Seine archivierten Anheftungen, Ausschlüsse und Entscheidungen zu Analysebefunden werden gelöscht. Das lässt sich nicht rückgängig machen. Das aktuelle Dashboard und die Entitätsfilter der Panels bleiben unverändert.\",\"retiredRemoved\":\"Archivierter Eintrag gelöscht.\",\"retiredRemovalMarker\":\"Löschung ausstehend · {actor} · {time}\",\"retiredRemoveRetry\":\"Löschung erneut versuchen\",\"retiredRemovalPending\":\"Die Löschung dieses archivierten Eintrags steht aus. Lade die Ansicht neu, rufe dann den Katalog auf und wähle „Löschung erneut versuchen“. Du kannst den Eintrag derzeit weder einsehen noch angeheftete Entitäten daraus übernehmen.\",\"statusUnavailable\":\"Nicht verfügbar\",\"documentTitle\":\"Dashboard-Titel: {title}\",\"documentKey\":\"Dashboard-Schlüssel: {key}\",\"registrationStatus\":\"Registrierung: {status}\",\"registrationRegistered\":\"Registriert\",\"registrationMissing\":\"Fehlt\",\"registrationReplaced\":\"Ersetzt\",\"observedCount\":\"Gespeicherte Beobachtungen: {count}\",\"clearObserved\":\"Erlernte Beobachtungen löschen\",\"clearObservedConfirm\":\"Alle {count} erlernten Beobachtungen für {dashboard} löschen? Diagnoserohdaten und manuelle Auswahlen bleiben erhalten. Das lässt sich nicht rückgängig machen. Die Entitätsfilter der Panels bleiben unverändert.\",\"observedCleared\":\"Erlernte Beobachtungen gelöscht. Diagnoserohdaten und manuelle Auswahlen sind erhalten geblieben. Die Entitätsfilter der Panels sind unverändert.\",\"reportDay\":\"Berichtstag {day}\",\"lastChange\":\"Letzte Änderung der Entitätsmenge im Dokument: {time} · hinzugefügt: {added} · entfernt: {removed} · {reasons}\",\"discoveryTitle\":\"So werden Entitäten gefunden\",\"discoveryHelp\":\"Panel Assistant findet die Entitäten, die dieses Dashboard verwendet, an drei Stellen. Jede Zeile zeigt, wann an der jeweiligen Stelle zuletzt etwas gefunden wurde.\",\"discoveryServer\":\"Dashboard-Konfiguration · Zuletzt gelesen am {time}. Gefundene Entitäten: {count}. Die Konfiguration wird beim Speichern des Dashboards und mindestens einmal pro Stunde gelesen.\",\"discoveryServerNever\":\"Dashboard-Konfiguration · Noch nicht gelesen.\",\"discoveryPanel\":\"Panel-Meldungen · Gemeldete Entitäten: {count}, zuletzt am {time}. Automatisch in den Filter aufgenommen, weil ein Panel sie benötigte: {added}. Nicht im Filter: {outside}.\",\"discoveryPanelNone\":\"Panel-Meldungen · In den letzten 30 Tagen hat kein Panel einen Bericht zu diesem Dashboard gesendet.\",\"discoveryBrowser\":\"Dashboard-Editor und Browser · Beobachtete Entitäten: {count}, zuletzt am {time}. Davon nicht im Filter: {outside}.\",\"discoveryBrowserNone\":\"Dashboard-Editor und Browser · Keine Überwachung. Panel Assistant fügt den Seiten von Home Assistant kein Skript hinzu und erfasst daher beim Bearbeiten eines Dashboards keine Entitäten. Beim Speichern des Dashboards beginnt das oben beschriebene Einlesen der Konfiguration.\",\"lastChangeUnavailable\":\"Letzte Änderung der Entitätsmenge im Dokument: {status}\",\"coverageStatus\":\"Abdeckung: {status}\",\"coverageUnqualified\":\"Nicht bestätigt\",\"panelConvergence\":\"Übereinstimmung auf den Panels: {status}\",\"bulkPin\":\"Auswahl anheften\",\"bulkAutomatic\":\"Auswahl auf automatisch setzen\",\"bulkExclude\":\"Auswahl ausschließen\",\"bulkSelectFirst\":\"Wähle zuerst mindestens eine Entität aus.\",\"bulkInactive\":\"Ausgewählte Entitäten mit einem noch nicht aktivierten Ausschluss: {count}. Aktiviere den Ausschluss jeweils in der zugehörigen Zeile oder entferne das Häkchen.\",\"bulkExcludeConfirmOne\":\"Einen Ausschluss für {count} ausgewählte Entität speichern? Die Entitätsfilter der Panels bleiben unverändert.\",\"bulkExcludeConfirmOther\":\"Ausschlüsse für {count} ausgewählte Entitäten speichern? Die Entitätsfilter der Panels bleiben unverändert.\",\"bulkExcludeReferenced\":\"Das gespeicherte Dashboard verweist auf {count} davon.\",\"bulkSaved\":\"{changed} von {requested} manuellen Auswahlen wurden in einem einzigen Vorgang geändert und gespeichert. Die Entitätsfilter der Panels bleiben unverändert.\",\"bulkSavedSkippedOne\":\"{changed} von {requested} manuellen Auswahlen wurden in einem einzigen Vorgang geändert und gespeichert. 1 Zeile blieb unverändert, weil Home Assistant keine Entität mit diesem Namen kennt. Die Entitätsfilter der Panels bleiben unverändert.\",\"bulkSavedSkippedOther\":\"{changed} von {requested} manuellen Auswahlen wurden in einem einzigen Vorgang geändert und gespeichert. {skipped} Zeilen blieben unverändert, weil Home Assistant keine Entitäten mit diesen Namen kennt. Die Entitätsfilter der Panels bleiben unverändert.\",\"selectedNone\":\"Keine Entität ausgewählt\",\"selectedOne\":\"{count} Entität ausgewählt\",\"selectedOther\":\"{count} Entitäten ausgewählt\",\"selectPage\":\"Alle angezeigten Entitäten auswählen\",\"selectEntity\":\"{entity} auswählen\",\"columnEntity\":\"Entität\",\"columnChanges\":\"Änderungen\",\"columnBytes\":\"Daten\",\"columnPeriod\":\"Letzte Stunde / letzte 24 Std.\",\"columnReason\":\"Grund\",\"columnLastRead\":\"Zuletzt gelesen\",\"columnMode\":\"Modus\",\"notRecorded\":\"Nicht aufgezeichnet\",\"volumeNote\":\"Die Werte unter „Änderungen“ und „Daten“ stammen aus der Recorder-Integration von Home Assistant. Sie zeigen die aufgezeichneten Zustandsänderungen der Entität in der letzten Stunde und in den letzten 24 Stunden sowie die Größe des in diesen Änderungen enthaltenen Zustands und seiner Attribute. Daraus lässt sich abschätzen, was ein Panel empfängt, das die Entität abonniert hat. Grün, Gelb und Rot kennzeichnen das untere, mittlere und obere Drittel der Entitäten dieses Dashboards. Beim Neuladen werden neuere Werte abgerufen. Home Assistant berechnet sie höchstens einmal alle fünf Minuten.\",\"volumeUnavailable\":\"Für „Änderungen“ und „Daten“ werden keine Werte angezeigt, weil die Recorder-Integration von Home Assistant nicht läuft.\",\"lastReadReportDay\":\"Zuletzt gelesen: {day}\"}"),
		profiles: /* @__PURE__ */ JSON.parse("{\"title\":\"Hardwareprofile\",\"note\":\"Gemeinsame Profile aktualisieren zugewiesene Panels nach dem Speichern automatisch. Offline-Panels werden beim erneuten Verbinden aktualisiert. Mitgelieferte Profile bleiben unverändert; bearbeiten Sie zum Anpassen eine Kopie. Verwende zur Wiederherstellung eines Panels den Abschnitt „Migration und Wiederherstellung“ weiter unten.\",\"about\":\"Über Hardwareprofile\",\"library\":\"Profile und Versionsverlauf\",\"librarySize\":\"Gespeicherte YAML-Daten: {size}\",\"delete\":\"Version löschen\",\"deleteConfirm\":\"Diese Version von „{profile}“ dauerhaft aus der Home Assistant-Bibliothek löschen? Kopien auf den Panels bleiben erhalten. Ein Panel könnte die Bibliothekskopie noch für die Wiederherstellung benötigen.\",\"deleted\":\"Version aus der Bibliothek gelöscht.\",\"new\":\"Neues Profil\",\"fork\":\"Kopie bearbeiten\",\"discard\":\"Änderungen verwerfen\",\"yaml\":\"Profil-YAML (zum Importieren YAML einfügen)\",\"save\":\"Profil speichern\",\"target\":\"Zielpanel\",\"inspect\":\"Panelstatus aktualisieren\",\"preview\":\"Für Panel validieren\",\"deliver\":\"An Panel übertragen\",\"panelProfiles\":\"Profile auf diesem Panel\",\"capture\":\"Revision vom Panel in die Bibliothek kopieren\",\"activate\":\"Bibliotheksrevision aktivieren (App neu starten)\",\"chooseProfile\":\"Profil oder Revision auswählen\",\"choosePanel\":\"Panel auswählen\",\"stock\":\"Mitgeliefert\",\"custom\":\"Benutzerdefiniert\",\"offline\":\"offline\",\"stockHelp\":\"Mitgelieferte Revisionen bleiben unverändert. Änderungen werden als benutzerdefinierte Revision gespeichert.\",\"customHelp\":\"Änderungen an der neuesten Revision aktualisieren alle zugeordneten Panels. Beim Speichern bleiben frühere Revisionen erhalten, die ein Panel möglicherweise benötigt.\",\"unsaved\":\"Nicht gespeicherte Änderungen. Mit „Prüfen“ werden sie getestet, ohne sie zu speichern. Beim Speichern eines gemeinsamen Profils werden die Panels aktualisiert, die es verwenden.\",\"keepDraft\":\"Speichern oder verwerfen Sie Ihre Änderungen, bevor Sie ein anderes Profil auswählen.\",\"forkHelp\":\"Bearbeiten und speichern Sie ein eigenständiges benutzerdefiniertes Profil. Die dem ursprünglichen Profil zugeordneten Panels behalten ihr aktuelles Profil.\",\"failed\":\"Der Vorgang ist fehlgeschlagen. Aktualisiere den Status und versuche es erneut.\",\"working\":\"Wird bearbeitet…\",\"saved\":\"Profil in der Bibliothek gespeichert.\",\"refreshed\":\"Panelstatus aktualisiert.\",\"validated\":\"Die Validierung hat ein Ergebnis geliefert. Prüfe vor der Übertragung die Details.\",\"delivered\":\"Revision übertragen. Das aktuelle Panelprofil wurde beibehalten.\",\"activationRequested\":\"Aktivierung angefordert. Aktualisiere den Status nach dem Neustart der App, um die aktive Revision zu überprüfen.\",\"refused\":\"Das Panel hat diesen Vorgang nicht abgeschlossen. Prüfe die Details.\",\"activationState\":\"Aktivierungsstatus\",\"active\":\"Aktives Profil\",\"reportedProfile\":\"Gemeldetes Profil\",\"reload\":\"Bibliothek und Zuweisungen neu laden\",\"profileType\":\"Mitgelieferter Paneltyp\",\"chooseType\":\"Paneltyp wählen\",\"assignType\":\"Profil als gemeinsamen Typstandard verwenden\",\"clearType\":\"Gemeinsamen Typstandard löschen\",\"assignPanel\":\"Profil für dieses Panel verwenden\",\"clearPanel\":\"Panelausnahme löschen\",\"storedAssignments\":\"Gespeicherte Zuweisungen (Panelausnahme hat Vorrang)\",\"desired\":\"Gewünschtes Profil\",\"assignmentSaved\":\"Zuordnung gespeichert. Zugewiesene Panels werden automatisch aktualisiert.\",\"offlineDesired\":\"Panel offline. Die gespeicherte Zuordnung bleibt erhalten und wird beim erneuten Verbinden angewendet. Das laufende Profil ist noch nicht bestätigt.\",\"reconcile\":\"Zugewiesene Revision an dieses Panel übertragen\",\"reconcileResult\":\"Übertragungsergebnisse empfangen. Zugewiesene Panels werden auch automatisch aktualisiert; prüfen Sie unten den bestätigten Betriebsstatus.\",\"migrate\":\"Panelinventar in die Bibliothek kopieren\",\"migration\":\"Kopiernachweis aktualisieren\",\"migrationComplete\":\"Kopie des exportierten Inventars vollständig.\",\"migrationIncomplete\":\"Kopie unvollständig. Erhaltene lokale Revisionen und Wiederherstellungsverweise stehen unten.\",\"migrationBound\":\"Die Erfassung bewahrt ursprüngliche Revisionen und Wiederherstellungsverweise. Gleiche wirksame Einstellungen können ein verwaltetes Profil teilen. Dieser Nachweis ist keine vollständige Sicherung und erlaubt nicht das Entfernen der Originale vom Panel.\",\"noMigration\":\"Kein Inventar-Kopiernachweis für dieses Panel.\",\"recovery\":\"Erhaltene Wiederherstellungsbytes\",\"chooseRecovery\":\"Version auswählen\",\"recoveryHelp\":\"Wiederherstellungsbytes werden getrennt von nutzbaren Bibliotheksprofilen aufbewahrt. Der Export erhält das gespeicherte YAML exakt; er prüft es nicht und weist es weder zu noch aktiviert er es.\",\"export\":\"Exaktes Wiederherstellungs-YAML exportieren\",\"exported\":\"Exaktes Wiederherstellungs-YAML exportiert.\",\"storageLoading\":\"Profilspeicher wird geladen…\",\"storageReady\":\"Profilspeicher ist beschreibbar.\",\"storageReadOnly\":\"Der Profilspeicher ist schreibgeschützt. Speichern und Zuweisen sind deaktiviert. Profile können weiterhin angezeigt und geprüft werden.\",\"storageUnreadable\":\"Profilspeicher konnte nicht gelesen werden. Zentrale Änderungen sind deaktiviert. Die angezeigten mitgelieferten Profile stellen keine leere, intakte Bibliothek dar. Lade nach der Wiederherstellung des Speichers neu.\",\"conflict\":\"Die Bibliothek wurde geändert. Dein Entwurf blieb erhalten und die Zuweisungen wurden aktualisiert. Prüfe den aktuellen Stand und wiederhole dann die gewünschte Aktion ausdrücklich.\",\"selection\":\"Profilauswahl des Panels\",\"stateAssigned\":\"Revision zugewiesen\",\"stateUnassigned\":\"Keine Zuweisung\",\"stateAmbiguous\":\"Zuweisung ist mehrdeutig: Mehrere Paneltypen oder Standards passen. Prüfe die passenden Typen und gemeinsamen Standards; lege bei Bedarf ausdrücklich eine Panelausnahme fest.\",\"statePending\":\"Warten auf automatische Profilaktualisierung\",\"stateDelivered\":\"Revision übertragen; Aktivierung unverändert\",\"stateRefused\":\"Übertragung abgelehnt\",\"assignmentChanged\":\"Zuweisungen wurden während der Übertragung geändert. Abgeschlossene Übertragungen bleiben unten erhalten. Aktuelle Zuweisungen wurden aktualisiert; prüfe sie vor einem ausdrücklichen neuen Versuch.\",\"validate\":\"Validieren\",\"validating\":\"YAML wird validiert…\",\"validationNeedsPanel\":\"Zum Prüfen ist ein verbundenes Panel erforderlich. Wähle eines unter „Prüfen auf“ aus.\",\"valid\":\"Gültiges Profil.\",\"incompatible\":\"Das Profil ist nicht kompatibel; behebe die gemeldeten Probleme.\",\"invalidProfile\":\"Ungültiges Profil\",\"noIssues\":\"Keine Validierungsprobleme.\",\"notValidated\":\"Noch nicht geprüft. Mit „Prüfen“ wird dieses YAML auf dem Panel getestet, ohne es zu speichern.\",\"yamlChanged\":\"Das YAML wurde geändert. Prüfe es vor dem Speichern.\",\"yamlChangedIssue\":\"Das YAML wurde geändert. Prüfe es erneut, um die Liste der Probleme zu aktualisieren.\",\"lineColumn\":\"Zeile {line}:{column}\",\"deliverSection\":\"Panel-Werkzeuge\",\"assignSection\":\"Gemeinsamer Typstandard\",\"assignHelp\":\"Verwenden Sie ein gemeinsames Profil für Panels desselben mitgelieferten Typs. Gespeicherte Änderungen aktualisieren alle diesem Profil zugeordneten Panels automatisch.\",\"panelOverrideSection\":\"Anderes Profil für ein einzelnes Panel verwenden\",\"panelOverrideHelp\":\"Jedes Panel kann ein anderes vollständiges Profil verwenden. Wählen Sie das Ziel unter Panel-Werkzeuge und legen Sie seine Ausnahme fest. Das Aufheben stellt den gemeinsamen Typstandard wieder her.\",\"effectiveTypeDefault\":\"Wirksame Quelle: gemeinsamer Typstandard\",\"effectivePanelOverride\":\"Wirksame Quelle: Panelausnahme\",\"effectiveUnassigned\":\"Wirksame Quelle: keine Zuweisung\",\"effectiveAmbiguous\":\"Wirksame Quelle: passende Typen nicht eindeutig\",\"effectiveUnavailable\":\"Wirksame Quelle: nicht aktuell ermittelt\",\"selectAuto\":\"Automatisch auswählen\",\"rollback\":\"Profil zurücksetzen\",\"selectAutoConfirm\":\"Die automatische Profilauswahl für {panel} verwenden? Die Panel-App wird möglicherweise neu gestartet.\",\"rollbackConfirm\":\"{panel} auf das letzte funktionierende Profil zurücksetzen? Die Panel-App wird möglicherweise neu gestartet.\",\"automaticRecoveryUncertain\":\"Dieses Panel meldet nicht, welches Profil die automatische Auswahl verwendet. Das Standardprofil von Panel Assistant kann das vom Panel gewählte Profil ersetzen.\",\"centralRecoveryManaged\":\"Eine zentrale Zuweisung oder die Regeln für Standardprofile können Vorrang vor dieser Wiederherstellungsaktion haben.\",\"recoverySection\":\"Migration und Wiederherstellung\",\"validationTitle\":\"Validierung\",\"comparedActive\":\"Vergleich mit aktivem Profil\",\"comparePending\":\"Prüfe das aktuelle YAML, um es mit dem laufenden Profil zu vergleichen.\",\"compareNoChanges\":\"Keine inhaltlichen Änderungen gegenüber dem aktiven Profil.\",\"compareUnset\":\"(nicht festgelegt)\",\"saveFollowers\":\"Das Speichern aktualisiert die zugeordneten Panels automatisch (Anzahl: {count}). Offline-Panels werden beim erneuten Verbinden aktualisiert.\",\"saveProfile\":\"Das Speichern erstellt die nächste Revision dieses gemeinsamen Profils. Zugeordnete Panels werden automatisch aktualisiert.\",\"copyHelp\":\"Dies ist eine eigenständige Kopie. Die dem ursprünglichen Profil zugeordneten Panels behalten ihr aktuelles Profil.\",\"openProfileFirst\":\"Das Profil ist nicht im Editor geöffnet. Wähle es erneut aus, um es zu senden.\",\"saveNew\":\"Beim Speichern wird ein neues benutzerdefiniertes Profil hinzugefügt.\",\"sharedReplaced\":\"Jemand hat dieses Profil geändert oder gelöscht, seit du es geöffnet hast. Mit „Kopie bearbeiten“ kannst du deine Änderungen als neues Profil behalten. Mit „Änderungen verwerfen“ lädst du den aktuellen Stand.\",\"copyNeedsChange\":\"Dieses YAML ist bereits als benutzerdefiniertes Profil vorhanden. Ändern Sie die Kopie vor dem Speichern; bestehende Profile und die ihnen zugeordneten Panels bleiben unverändert.\",\"revisionHistory\":\"Frühere Revision (schreibgeschützt); bearbeiten Sie eine Kopie zur eigenständigen Verwendung.\",\"followingSection\":\"Automatische Profilaktualisierungen\",\"followingHelp\":\"Mitgelieferte Profile folgen automatisch den Aktualisierungen der Distribution. Gemeinsame Profile folgen gespeicherten Änderungen. Hier werden nur wartende Panels und Panels mit Handlungsbedarf aufgeführt.\",\"desiredRevision\":\"Gewünschte Revision\",\"appliedRevision\":\"Bestätigte laufende Revision\",\"stateOffline\":\"Warten auf erneute Panel-Verbindung\",\"stateApplying\":\"Profil wird angewendet\",\"stateApplied\":\"Angewendet\",\"stateRejected\":\"Profil abgelehnt; letztes funktionierendes Profil beibehalten\",\"stateRolledBack\":\"Profil zurückgesetzt; letztes funktionierendes Profil beibehalten\",\"stateUnsupported\":\"Für automatische Profile ist ein Update der Panel-App erforderlich\",\"stateError\":\"Profilaktualisierung fehlgeschlagen\",\"stateUnknown\":\"Nicht bestätigt\",\"noFollowers\":\"Keine Panels verfügbar.\",\"discoveryActive\":\"Profilspezifische Erkennungsregeln sind aktiv.\",\"discoveryPending\":\"Profilspezifische Erkennungsregeln warten auf den Start.\",\"discoveryFailed\":\"Einige profilspezifische Erkennungsregeln konnten nicht gestartet werden.\",\"discoverySection\":\"Geräteerkennung\",\"migrationGroups\":\"Gleiche wirksame Einstellungen teilen ein Profil. Ursprüngliche Revisionen und Bezeichnungen bleiben im Nachweis erhalten.\",\"sourceRevisions\":\"Ursprüngliche Revisionen\",\"savedFollowing\":\"Profil gespeichert. Zugeordnete Panels werden automatisch aktualisiert.\",\"historical\":\"Frühere Revision\",\"editingShared\":\"Gemeinsames Profil bearbeiten\",\"fleetHelp\":\"Beginnen Sie mit den von Ihren Panels gemeldeten Profilen und ihren gespeicherten Zuordnungen. Schalten Sie den Schalter aus, um die übrige Bibliothek zu durchsuchen.\",\"fleetReading\":\"Profile werden von Ihren Panels gelesen…\",\"fleetUnknown\":\"Einige Panels konnten nicht ausgelesen werden. Ihre aktuelle Profilnutzung ist unbekannt.\",\"fleetEmpty\":\"Keine passenden Bibliotheksprofile wurden gemeldet oder zugeordnet. Schalten Sie den Schalter aus, um alle Profile zu durchsuchen, oder kopieren Sie eine Panel-Revision mit den Panel-Werkzeugen in die Bibliothek.\",\"fleetOnlyOnPanel\":\"Diese genaue Revision ist nur auf dem Panel vorhanden. Kopieren Sie sie mit den Panel-Werkzeugen in die Bibliothek.\",\"fleetCount\":\"Meldende Panels: {count}\",\"usageSection\":\"Wo dieses Profil verwendet wird\",\"usageHelp\":\"Von Panels gemeldete Profile und gespeicherte Zuordnungen werden getrennt angezeigt. Passende Hardware allein bedeutet nicht, dass ein Profil verwendet wird.\",\"usageNone\":\"Keine Panels haben dieses Profil gemeldet.\",\"usageFollowing\":\"Diesem Profil folgend\",\"usageLastObserved\":\"Zuletzt beobachtetes Profil; aktuelle Nutzung nicht bestätigt\",\"updatesSummary\":\"{enrolled} von {total} Panels angemeldet · aktuell: {current} · wartend: {waiting} · Handlungsbedarf: {attention}\",\"updateSource\":\"Aktualisierungsquelle\",\"sourceSupplied\":\"Mitgeliefertes Profil automatisch\",\"sourceType\":\"Gemeinsamer Typstandard\",\"sourcePanel\":\"Panelspezifische Überschreibung\",\"sourceAssigned\":\"Gespeicherte Zuordnung\",\"sourceNotEnrolled\":\"Nicht angemeldet\",\"stateCurrent\":\"Aktuell\",\"runningUnknown\":\"Laufendes Profil nicht bestätigt\",\"updateTarget\":\"Aktualisierungsziel\",\"stateNotEnrolled\":\"Nicht angemeldet\",\"effectiveSupplied\":\"Wirksame Quelle: mitgeliefertes automatisches Standardprofil\",\"viewFleetOnly\":\"Nur Profile, die Ihre Panels verwenden\",\"panelsSection\":\"Deine Panels\",\"panelsHelp\":\"Ein Panel verwendet automatisch das Profil für seine Hardware, sofern du hier kein anderes auswählst.\",\"panelsCount\":\"{count} Panels\",\"panelsAttention\":\"{count} erfordern Aufmerksamkeit\",\"panelsOffline\":\"{count} offline\",\"columnPanel\":\"Panel\",\"columnProfile\":\"Profil\",\"columnState\":\"Status\",\"profileFor\":\"Profil für {panel}\",\"automatic\":\"Automatisch\",\"automaticNamed\":\"Automatisch · {profile}\",\"everyType\":\"{profile} · für alle Panels vom Typ {type}\",\"stateUpToDate\":\"Aktuell\",\"stateRunning\":\"Aktiv\",\"offlineShort\":\"Offline\",\"updatesOnReconnect\":\"Wird beim erneuten Verbinden aktualisiert\",\"keptLastWorking\":\"Letztes funktionierendes Profil wurde beibehalten\",\"sendAgain\":\"Erneut senden\",\"editSection\":\"Profil bearbeiten\",\"profileMenu\":\"Profil\",\"groupUsed\":\"Von deinen Panels verwendet\",\"groupEarlier\":\"Frühere Versionen von {profile}\",\"groupCustom\":\"Andere benutzerdefinierte Profile\",\"groupSupplied\":\"Andere mitgelieferte Profile\",\"readOnlyVersion\":\"Version {label} (schreibgeschützt)\",\"usedBy\":\"Wird von {panels} verwendet.\",\"yamlLines\":\"Profil-YAML · {count} Zeilen\",\"openFull\":\"Vollansicht öffnen\",\"closeFull\":\"Vollansicht schließen\",\"grip\":\"Ziehen, um mehr Zeilen anzuzeigen\",\"deleteVersion\":\"Diese Version löschen…\",\"checkSection\":\"Auf einem Panel prüfen\",\"checkOn\":\"Prüfen auf\",\"check\":\"Prüfen\",\"checkHelp\":\"Das Panel testet das Profil, ohne es zu speichern oder zu verwenden.\",\"sendSection\":\"Senden\",\"saveNothing\":\"Noch nichts zu speichern.\",\"tryOn\":\"Auf {panel} ausprobieren\",\"tryOnHelp\":\"Wechselt auf {panel} zu diesem Profil. Andere Panels behalten ihr Profil. Unter „Deine Panels“ kannst du die Änderung rückgängig machen.\",\"tryNeedsSave\":\"Speichere zuerst das Profil.\",\"useForType\":\"Für alle Panels vom Typ {type} verwenden\",\"useForTypeHelp\":\"Panels mit dieser Hardware, die ihr automatisches Profil nutzen, wechseln zu diesem Profil. Panels mit einem eigens ausgewählten Profil behalten es.\",\"stopForType\":\"Für alle Panels vom Typ {type} nicht mehr verwenden\",\"stopForTypeHelp\":\"Diese Panels kehren zu ihrem automatischen Profil zurück.\",\"noType\":\"Öffne ein Profil, um es für alle Panels mit der passenden Hardware zu verwenden.\",\"toolsSub\":\"· auf einem Panel installierte Profile\",\"toolsPanel\":\"Panel\",\"refresh\":\"Aktualisieren\",\"installedNone\":\"Auf diesem Panel ist kein Profil aktiv, und keines passt zu seiner Hardware.\",\"installedOffline\":\"{panel} ist offline.\",\"installedReading\":\"{panel} wird ausgelesen…\",\"chipRunning\":\"Aktiv\",\"chipSwitching\":\"Wechsel läuft\",\"chipLastRunning\":\"Zuletzt als aktiv gemeldet\",\"chipLastSwitching\":\"Zuletzt als Wechselziel gemeldet\",\"rowAuto\":\"automatisch für diese Hardware ausgewählt\",\"rowPinned\":\"für dieses Panel ausgewählt\",\"rowMatches\":\"passt zu dieser Hardware\",\"copyToLibrary\":\"In die Bibliothek kopieren\",\"useThis\":\"Dieses Profil verwenden\",\"matchedOn\":\"Übereinstimmung bei {predicates}\",\"matchPredicate\":\"{field}: {actual} (Regel: {operator} „{value}“)\",\"matchProductName\":\"Produktname\",\"matchModel\":\"Modell\",\"matchDevice\":\"Gerät\",\"matchEquals\":\"ist gleich\",\"matchStartsWith\":\"beginnt mit\",\"matchContains\":\"enthält\",\"panelFacts\":\"Dieses Panel meldet den Produktnamen {product}, das Modell {model} und das Gerät {device}. Anhand dieser Angaben werden passende mitgelieferte Profile ermittelt.\",\"lastReply\":\"Letzte Antwort des Panels\",\"recoveryTitle\":\"Wiederherstellung\",\"recoverySub\":\"· bei Problemen mit dem Profil eines Panels\",\"recoveryFor\":\"Für {panel} (unter „Prüfen auf“ und „Panel-Werkzeuge“ ausgewählt). Jede der folgenden Aktionen kann die Panel-App neu starten.\",\"goAutomatic\":\"Zur automatischen Auswahl zurückkehren\",\"rollBackLast\":\"Letztes funktionierendes Profil wiederherstellen\",\"previousVersions\":\"Frühere Versionen\",\"openInEditor\":\"Im Editor öffnen\",\"previousHelp\":\"Öffnet die Version unter „Profil bearbeiten“ als neues, noch nicht gespeichertes Profil. Bis zum Speichern ändert sich nichts.\",\"openedCopy\":\"Als neues, noch nicht gespeichertes Profil geöffnet. Bis zum Speichern ändert sich nichts.\",\"runsProfile\":\"Verwendet {profile}\",\"lastRanProfile\":\"Zuletzt als aktiv gemeldet: {profile}\",\"rowSelected\":\"für dieses Panel ausgewählt, aber noch nicht aktiv\",\"chooseTypeHelp\":\"Wähle die Hardware aus, für die dieses benutzerdefinierte Profil gedacht ist.\"}"),
		backups: {
			reclaimPending: "Die Bereinigung der Sicherungen auf dem Panel steht aus.",
			reclaimCompleted: "Die Bereinigung der Sicherungen auf dem Panel ist abgeschlossen.",
			reclaimRetained: "Lokale Sicherungsdateien wurden auf dem Panel behalten.",
			reclaimFailed: "Die Bereinigung der Sicherungen auf dem Panel konnte nicht abgeschlossen werden.",
			reclaimBytes: "Auf dem Panel wurden {size} freigegeben.",
			reclaimBusy: "Das Panel ist beschäftigt.",
			reclaimOffline: "Das Panel ist offline.",
			reclaimUnsupported: "Diese Version der Panel-App unterstützt die Bereinigung nicht.",
			reclaimChanged: "Die lokale Sicherung hat sich vor der Bereinigung geändert.",
			reclaimLocalRecovery: "Das Panel benötigt weiterhin eine lokale Kopie zur Wiederherstellung.",
			reclaimAmbiguous: "Die lokale Sicherung konnte nicht überprüft werden.",
			reclaimDeleteFailed: "Das Panel konnte die lokale Sicherung nicht entfernen.",
			reclaimCentralUnavailable: "Die Wiederherstellungskopie in Home Assistant konnte nicht überprüft werden.",
			reclaimExpired: "Die Bereinigungsanfrage ist abgelaufen.",
			reclaimReadOnly: "Der Speicher des Panels ist schreibgeschützt.",
			reclaimTransferFailed: "Die lokale Sicherung konnte nicht nach Home Assistant kopiert werden.",
			recoveryFiles: "Dateien für die manuelle Wiederherstellung",
			recoveryFilesHelp: "Lade eine SQLite-Datei für die manuelle Wiederherstellung herunter.",
			backupPinned: "Diese Sicherung wird noch für die Bereinigung der Sicherungen auf dem Panel benötigt.",
			intro: "Panel Assistant sichert die Einstellungen jedes Panels täglich, bei jeder Änderung und vor jedem App-Update. Mit einer Sicherung kannst du den vorherigen Zustand eines Panels wiederherstellen oder ein neues Panel mit der Sicherung eines alten einrichten.",
			loading: "Sicherungen werden gelesen…",
			loadFailed: "Die Sicherungen konnten nicht gelesen werden.",
			noPanels: "Es wurden noch keine Panels hinzugefügt.",
			removed: "Entfernt",
			removedPanelName: "{panel} (entfernt)",
			lastBackup: "Letzte Sicherung: {time} · {reason}",
			noBackups: "Noch keine Sicherungen",
			automaticBackupsUnavailable: "Automatische Sicherungen erfordern eine verbundene Panel-App, die ohne Bestätigung sichern kann. „Jetzt sichern“ kann eine Bestätigung am Panel erfordern.",
			whenBackedUp: "Die erste Sicherung wird bei der nächsten täglichen Prüfung erstellt. Mit „Jetzt sichern“ kannst du sie sofort erstellen.",
			checkStored: "Letzte Prüfung: {time} · Die Einstellungen hatten sich geändert, daher wurde eine Sicherung gespeichert.",
			checkUnchanged: "Letzte Prüfung: {time} · Es gab keine Änderungen.",
			checkFailed: "Letzte Prüfung: {time} · Das Panel konnte nicht gesichert werden.",
			notChecked: "Noch nicht geprüft",
			spaceUsed: "Die Sicherungen belegen {size}.",
			removedNote: "Am {removed} aus Home Assistant entfernt. Die Sicherungen werden am {due} gelöscht. Bis dahin kannst du eine davon auf einem neuen Panel wiederherstellen.",
			triggerScheduled: "Tägliche Sicherung",
			triggerChange: "Einstellungen geändert",
			triggerBeforeUpdate: "Vor einem App-Update",
			triggerBeforeRestore: "Vor einer Wiederherstellung",
			triggerManual: "Manuelle Sicherung",
			backupsOne: "1 Sicherung gespeichert",
			backupsMany: "{count} Sicherungen gespeichert",
			appBuild: "App-Build {build}",
			backUpNow: "Jetzt sichern",
			backingUp: "Sicherung wird erstellt…",
			backedUp: "Sicherung erstellt.",
			backUpFailed: "Das Panel konnte nicht gesichert werden. Es muss mit Home Assistant verbunden sein.",
			download: "Herunterladen",
			downloadFailed: "Die Sicherung konnte nicht heruntergeladen werden.",
			restore: "Wiederherstellen…",
			delete: "Löschen",
			deleteConfirm: "Die Sicherung vom {time} löschen? Das lässt sich nicht rückgängig machen.",
			deleted: "Sicherung gelöscht.",
			deleteFailed: "Die Sicherung konnte nicht gelöscht werden.",
			notKept: "Diese Sicherung ist nicht mehr verfügbar.",
			fromAnother: "Aus der Sicherung eines anderen Panels wiederherstellen",
			fromAnotherHelp: "Wenn dieses Panel ein anderes ersetzt, kannst du es mit der Sicherung des alten Panels einrichten.",
			chooseBackup: "Sicherung auswählen",
			restoreTitle: "{panel} mit seiner Sicherung vom {time} wiederherstellen?",
			restoreTitleOther: "{panel} mit der Sicherung von {source} vom {time} wiederherstellen?",
			previewing: "{panel} wird gefragt, was sich durch diese Sicherung ändern würde…",
			previewNoSummary: "Das Panel hat keine Zusammenfassung der Änderungen geliefert.",
			previewSettings: "Wiederherzustellende Einstellungen: {count}",
			previewProfiles: "Wiederherzustellende Panel-Profile: {count}",
			previewWakeWords: "Wiederherzustellende Aktivierungswörter: {count}",
			previewCompanion: "Die Anmeldesitzung in der Home Assistant Companion-App würde wiederhergestellt.",
			previewSkipped: "Für dieses Panel nicht zutreffend und daher übersprungen: {items}",
			previewRestart: "Zum Abschluss startet das Panel neu.",
			previewStateUnavailable: "Ein Teil des gespeicherten Zustands konnte nicht aus dieser Sicherung gelesen werden und bleibt unverändert.",
			restoreSafety: "Vor der Wiederherstellung sichert Panel Assistant den aktuellen Zustand von {panel}, damit du den Vorgang rückgängig machen kannst.",
			restoreNow: "Jetzt wiederherstellen",
			cancel: "Abbrechen",
			close: "Schließen",
			restoring: "{panel} wird gesichert und anschließend wiederhergestellt…",
			restoreStarted: "{panel} stellt die Sicherung jetzt wieder her.",
			restoreNotBackedUp: "Das Panel konnte vorab nicht gesichert werden. Deshalb wurde nichts wiederhergestellt.",
			restoreRefused: "Das Panel hat die Sicherung nicht wiederhergestellt: {reason}",
			restoreFailed: "Die Wiederherstellung konnte nicht gestartet werden. Es wurde nichts geändert.",
			notConnected: "Für die Wiederherstellung muss das Panel mit Panel Assistant verbunden sein. Es wurde nichts geändert.",
			panelBusy: "Auf dem Panel läuft gerade ein anderer Vorgang, etwa ein Update. Es wurde nichts geändert. Versuch es nach Abschluss erneut.",
			previewFailed: "Das Panel konnte keine Vorschau für diese Sicherung erstellen. Es wurde nichts geändert. Das Panel muss mit Home Assistant verbunden sein."
		},
		overview: {
			empty: "Mit Home Assistant sind noch keine Panels verbunden.",
			summaryPanels: "{count} Panels",
			summaryPanelsOne: "{count} Panel",
			summaryOnline: "{count} online",
			summaryAttention: "{count} mit Handlungsbedarf",
			summaryAttentionOne: "{count} mit Handlungsbedarf",
			summaryRestarting: "{count} starten neu",
			summaryOffline: "{count} offline",
			statusOnline: "Online",
			statusConnected: "Verbunden",
			statusAttention: "Handlungsbedarf",
			statusOffline: "Offline",
			statusNotLoaded: "Nicht geladen",
			statusRestarting: "Neustart läuft",
			status_another_home_assistant: "Bei einem anderen Home Assistant angemeldet",
			status_cannot_reach_home_assistant: "Home Assistant ist nicht erreichbar",
			status_certificate_untrusted: "Das Zertifikat von Home Assistant ist nicht vertrauenswürdig",
			status_not_signed_in: "Nicht bei Home Assistant angemeldet",
			restart_update: "Aktualisierung läuft · in etwa einer Minute wieder verfügbar",
			restart_settings: "Einstellungen werden übernommen · gleich wieder verfügbar",
			restart_recovery: "Wiederherstellung läuft · gleich wieder verfügbar",
			restart_reboot: "Systemneustart läuft · in etwa einer Minute wieder verfügbar",
			repairOpen: "Für dieses Panel ist eine Reparatur offen",
			moreRepairs: "{text} (+{count} weitere)",
			fix: "Beheben",
			app: "App",
			update: "Update {version}",
			updateOpen: "Dieses Update öffnen, um es zu installieren",
			address: "Adresse",
			up: "Betriebszeit",
			lastSeen: "Zuletzt gesehen",
			ago: "vor {time}",
			cpu: "CPU",
			memory: "Arbeitsspeicher",
			soc: "SoC",
			wifi: "Wi-Fi",
			screen: "Bildschirm",
			brightness: "Helligkeit",
			off: "aus",
			dashboard: "Dashboard",
			dashboardTitle: "Zeigt das Dashboard an oder lädt es neu, wenn es bereits angezeigt wird",
			identify: "Identifizieren",
			identifying: "Identifizierung läuft…",
			view: "Anzeigen und steuern",
			viewOnly: "Anzeigen",
			reboot: "Neu starten",
			rebootNow: "Jetzt neu starten",
			cancel: "Abbrechen",
			failed: "{panel} war nicht erreichbar. Es wurde nichts geändert.",
			whyOffline: "Die Bedienelemente sind wieder verfügbar, sobald sich das Panel erneut verbindet.",
			whyRestarting: "Die Bedienelemente sind wieder verfügbar, sobald das Panel zurück ist.",
			whyNoSession: "Die Bedienelemente sind wieder verfügbar, sobald sich das Panel mit Panel Assistant verbindet.",
			refresh: "↻ Aktualisieren",
			close: "Schließen",
			back: "← Zurück",
			launcher: "Launcher",
			androidSettings: "Android-Einstellungen",
			capturing: "Screenshot wird erstellt…",
			tapHint: "Klicke auf das Bild, um an dieser Stelle auf das Panel zu tippen.",
			viewOnlyHint: "Dieses Panel kann seinen Bildschirm anzeigen, aber keine Tippbefehle empfangen.",
			shotFailed: "Das Panel hat keinen Screenshot gesendet. Wähle „Aktualisieren“ und versuche es erneut.",
			sendingTap: "Tippbefehl wird gesendet…",
			tapDone: "Tippbefehl gesendet. Screenshot aktualisiert.",
			tapUnknown: "Das Ergebnis des Tippbefehls ist unklar. Ein Screenshot wird erstellt…",
			tapUnknownDone: "Das Ergebnis des Tippbefehls ist unklar. Hier ist der aktuelle Bildschirm des Panels.",
			sending: "Wird gesendet…",
			sentShort: "Gesendet.",
			sent: "Gesendet. Ein Screenshot wird erstellt…",
			sentDone: "Gesendet. Screenshot aktualisiert.",
			commandFailed: "Das Panel hat den Befehl nicht ausgeführt. Es wurde nichts geändert."
		}
	},
	es: {
		sidebar: {
			reportOpen: "Enviar al desarrollador",
			reportDisclosure: "Al enviar el informe, se comparten con el desarrollador, a través de un servicio de soporte privado, los datos del panel y los avisos recientes del panel que estén disponibles.",
			reportPreview: "Vista previa del informe",
			reportCopy: "Copiar informe",
			reportReference: "Referencia del informe",
			reportCopyReference: "Copiar referencia",
			reportClose: "Cerrar",
			reportSend: "Enviar",
			reportLoading: "Preparando el informe…",
			reportSending: "Enviando el informe…",
			reportSent: "Informe enviado.",
			reportRefresh: "El informe ya no está disponible. Cierra y vuelve a abrir este cuadro de diálogo para actualizarlo.",
			reportLoadFailed: "No se pudo preparar el informe. Cierra y vuelve a abrir este cuadro de diálogo para intentarlo de nuevo.",
			reportSendFailed: "No se pudo enviar el informe. Selecciona «Enviar» para intentarlo de nuevo.",
			reportCopied: "Copiado al portapapeles.",
			reportSelected: "El texto está seleccionado. Usa el comando de copia de tu dispositivo.",
			title: "Panel Assistant",
			versionLabel: "{version}, compilación {build}",
			menu: "Abrir navegación",
			choosePanel: "Panel",
			more: "Más opciones",
			addPanel: "Añadir panel",
			integrationSettings: "Configuración de la integración",
			device: "Dispositivo de Home Assistant de este panel",
			showDevice: "Mostrar dispositivo",
			github: "GitHub",
			unreachable: "inaccesible",
			connectionDetails: "Detalles de la conexión",
			connectionPoll: "Última comprobación de disponibilidad correcta: {time} ({age}).",
			connectionNoPoll: "No se ha registrado ninguna comprobación de disponibilidad correcta.",
			connectionSessionUp: "El panel tiene una sesión activa con Home Assistant.",
			connectionSessionDown: "El panel no tiene ninguna sesión activa con Home Assistant.",
			connectionAttempt: "Home Assistant comprobó {address}: {outcome}.",
			connectionNoAttempt: "No se ha registrado ninguna comprobación directa de disponibilidad para la dirección actual.",
			connectionSeconds: "hace {count} s",
			connectionMinutes: "hace {count} min",
			connectionHours: "hace {count} h",
			connectionDays: "hace {count} d",
			connectionTimeout: "se agotó el tiempo de espera de la comprobación de disponibilidad",
			connectionRefused: "se rechazó la conexión",
			connectionTls: "falló la conexión segura",
			connectionDns: "no se pudo resolver la dirección",
			connectionInvalid: "la comprobación de disponibilidad recibió una respuesta no válida",
			connectionIdentity: "el dispositivo que respondió no coincide con este panel",
			connectionFailed: "falló la comprobación de disponibilidad",
			connectionAnswered: "el panel respondió a la comprobación de disponibilidad",
			restarting: "Reiniciando ({reason})",
			restartingNext: "Este panel volverá a estar disponible automáticamente. No es necesario actualizar la página.",
			not_loaded: "sin cargar",
			opening: "Abriendo {panel}…",
			loadingHint: "Un momento",
			empty: "Aún no hay paneles vinculados.",
			failed: "No se pudo abrir el panel. Se volverá a intentar en breve.",
			admin: "Un administrador debe abrir esta página.",
			unreachableBody: "Home Assistant no puede acceder a este panel en este momento.",
			notLoadedBody: "Este panel no está cargado en Home Assistant.",
			closed: "Este panel se cerró.",
			frameTitle: "Interfaz del panel",
			picklesStory: "Pickles el panda se ha escapado y está causando estragos. Es lento y testarudo, así que traerlo de vuelta puede llevar un momento.",
			unreachableNext: "Comprueba que el panel esté encendido y conectado a tu red.",
			notLoadedNext: "Abre Configuración de la integración para comprobar la conexión de este panel.",
			failedNext: "Espera un momento mientras volvemos a intentarlo, o elige otro panel.",
			closedNext: "Elige otro panel o espera a que este panel vuelva a conectarse.",
			pillOpening: "Abriendo",
			pillUnreachable: "Inaccesible",
			pillNotLoaded: "Sin cargar",
			pillRetrying: "Reintentando",
			pillClosed: "Cerrado"
		},
		updateIndicator: {
			updateStatus: "Actualizaciones de Panel Assistant",
			updatePrereleaseOn: "Las versiones preliminares están activadas.",
			updatePrereleaseOff: "Las versiones preliminares están desactivadas.",
			updatePrereleaseDisabled: "En Entidades deshabilitadas, en la página del dispositivo de HACS, abre Versión preliminar. En sus ajustes, activa Habilitado y selecciona Actualizar. Cuando aparezca el interruptor Versión preliminar, actívalo.",
			updatePrereleaseUnknown: "El estado de las versiones preliminares no está disponible.",
			updateOpenStore: "Abrir la configuración de la tienda",
			updateOpenHacsDevice: "Abrir dispositivo de HACS",
			updateAvailable: "Panel Assistant {version} está disponible",
			updateInstalling: "Instalando Panel Assistant {version}…",
			updateCurrent: "Tienes la versión {version}.",
			updateNotes: "Notas de la versión",
			updateInstall: "Instalar…",
			updateRestartTitle: "Reinicia Home Assistant para terminar la actualización",
			updateRestartDetail: "La versión {installed} está instalada, pero la versión {loaded} seguirá en ejecución hasta que se reinicie Home Assistant.",
			updateRestart: "Reiniciar…",
			updateRestartConfirm: "¿Reiniciar Home Assistant ahora? No estará disponible durante el reinicio.",
			updateRestartNow: "Reiniciar",
			updateCancel: "Cancelar",
			updateRestartFailed: "No se pudo reiniciar Home Assistant: {error}"
		},
		haInstall: {
			title: "Instalar Panel Assistant en un panel",
			introduction: "Conecta el panel a este ordenador con un cable USB. Una nueva ventana lo encontrará e instalará la aplicación.",
			release: "Versión",
			loading: "Cargando versiones…",
			catalogError: "No se pudo cargar la lista de versiones.",
			empty: "Aún no hay versiones disponibles. Vuelve a intentarlo más tarde.",
			choose: "Versión recomendada",
			otherVersions: "Elegir otra versión",
			testing: "versión de prueba",
			devBuild: "desarrollo",
			retry: "Volver a intentar",
			start: "Continuar",
			cancel: "Cancelar",
			ready: "",
			unavailable: "El instalador no está disponible. Actualiza Panel Assistant y vuelve a intentarlo.",
			admin: "Pide a un administrador de Home Assistant que instale los paneles.",
			waiting: "Continúa en la nueva ventana.",
			preparing: "Preparando la aplicación…",
			downloading: "Preparando la aplicación…",
			verifying: "Preparando la aplicación…",
			verified: "Continúa en la nueva ventana.",
			installed: "Panel Assistant está instalado. Termina de configurar el panel en la ventana que abriste para la instalación y después cierra esta pestaña.",
			cancelled: "Cancelado.",
			popup_blocked: "Tu navegador bloqueó la nueva ventana. Permite las ventanas emergentes para esta página y pulsa Continuar.",
			invalid_request: "Elige primero una versión.",
			failed: "No ha funcionado. Pulsa Continuar para volver a intentarlo."
		},
		installer: {
			title: "Configura tu panel",
			preparing: "Preparando la aplicación…",
			preparingSlow: "La aplicación aún se está preparando. Mantén abierta la pestaña de Home Assistant.",
			connectHeading: "Conecta tu panel",
			connectBody: "Conecta el panel a este ordenador con un cable USB y pulsa Buscar mi panel.",
			usbDebugging: "La depuración por USB debe estar activada en los ajustes de desarrollador del panel.",
			usbDebuggingHelp: "Cómo activarla",
			connect: "Buscar mi panel",
			allowHeading: "Autoriza este ordenador",
			allowBody: "En el panel, marca «Permitir siempre desde este ordenador» y toca Permitir, para que Panel Assistant pueda actualizarlo más adelante sin el cable.",
			checkingPanel: "Comprobando tu panel…",
			confirmHeading: "Listo para instalar",
			confirmBody: "Esto instala la aplicación y la convierte en la pantalla de inicio de tu panel. Panel Assistant no elimina ni desactiva tus otras aplicaciones.",
			install: "Instalar",
			restartedDifferentVersion: "Un intento anterior de instalación usó una versión diferente. Ese intento se ha dejado de lado.",
			alreadyInstalledHeading: "Ya instalada",
			alreadyInstalledBody: "Esta versión ya está en tu panel. Continúa para terminar la configuración; no se copia ni se reinstala nada.",
			continueSetup: "Continuar",
			progressHeading: "Instalando",
			stepCopying: "Copiando la aplicación a tu panel…",
			stepFinishingCopy: "Terminando la copia…",
			stepInstalling: "Instalando…",
			stepStarting: "Iniciando la aplicación…",
			stepPermissions: "Dando a la aplicación lo que necesita para funcionar…",
			stepOpening: "Abriendo la configuración de tu panel…",
			stepWebView: "Actualizando el motor del navegador del panel…",
			stepWebViewUpdated: "El motor del navegador del panel está actualizado.",
			stepWebViewKept: "El motor del navegador del panel se ha dejado tal como estaba.",
			keepConnected: "Mantén el cable conectado hasta que termine.",
			doneHeading: "Instalada",
			doneOpening: "Te estamos llevando a la configuración de tu panel…",
			doneManual: "Termina la configuración en la pantalla del panel.",
			openSetup: "Abrir la configuración del panel",
			errorHeading: "No ha funcionado",
			tryAgain: "Volver a intentar",
			backToHa: "Volver a Home Assistant",
			details: "Detalles para soporte",
			unsupported: "Este navegador no puede comunicarse con dispositivos USB. Abre esta página en Chrome o Edge en un ordenador.",
			handoffFailure: "No se pudo obtener la aplicación de Home Assistant. Vuelve a Home Assistant y empieza de nuevo.",
			noSelection: "No se eligió ningún panel. Pulsa Buscar mi panel y selecciónalo en la lista, o prueba con otro cable: algunos cables alimentan el panel, pero no transmiten datos.",
			connectionTimeout: "El panel no respondió. Comprueba que el cable esté bien conectado o cámbialo: un cable puede alimentar el panel sin transmitir datos.",
			disconnected: "El panel se desconectó. Vuelve a conectarlo, espera a que inicie y pulsa Volver a intentar.",
			cancelled: "Cancelado.",
			pageClosed: "La página se cerró.",
			progress: "Progreso",
			installProgress: "Progreso de la instalación",
			licenses: "Licencias de terceros",
			doneAnotherHomeAssistant: "Este panel tiene la sesión iniciada en otro Home Assistant. Cambia de Home Assistant e inicia sesión en el panel para conectarlo aquí.",
			reconnectedHeading: "Panel Assistant vuelve a llegar a este panel",
			reconnectedBody: "Este panel ya tiene la app, así que no se ha instalado nada. Home Assistant ya puede actualizarla a través de tu red."
		},
		errors: {
			installErrorGeneric: "Algo salió mal. Mantén el panel conectado y pulsa Volver a intentar.",
			installErrorUsbBusy: "Otra aplicación está usando la conexión USB. Cierra las demás aplicaciones que usen la conexión USB del panel y pulsa Volver a intentar.",
			installErrorBusy: "El panel está ocupado con otra instalación. Espera un minuto y vuelve a intentarlo.",
			installErrorStorage: "Este navegador no pudo guardar el progreso. Permite que este sitio almacene datos y vuelve a intentarlo.",
			installErrorTarget: "Se conectó un panel diferente. Conecta el mismo panel y vuelve a intentarlo.",
			installErrorArtifact: "No se pudo comprobar la descarga de la aplicación. Vuelve a Home Assistant y empieza de nuevo.",
			installErrorNotClean: "Este panel ya tiene la aplicación. Actualízala desde Home Assistant.",
			installErrorIncompatible: "Este panel no puede ejecutar esta versión de la aplicación.",
			installErrorConnection: "Se perdió la conexión con el panel. Mantenlo conectado y pulsa Volver a intentar.",
			installErrorHealth: "La aplicación está instalada, pero aún no ha iniciado. Espera un momento y vuelve a intentarlo.",
			installErrorPermissions: "La aplicación está instalada, pero no se pudieron confirmar sus permisos. Volver a intentarlo es seguro: mantén el panel conectado y pulsa Volver a intentar."
		},
		journey: {
			version: "Versión",
			connect: "Conectar",
			install: "Instalar",
			setup: "Configurar"
		},
		sidebarReason: {
			update: "actualización",
			settings: "configuración",
			recovery: "recuperación",
			reboot: "reinicio del sistema"
		},
		support: {
			stopped: "Detenido",
			cause: "Causa",
			failedCheck: "Comprobación fallida",
			error: "Error",
			release: "Versión",
			panel: "Panel",
			copied: "Copiado",
			savedProgress: "Progreso guardado",
			earlierCopy: "Copia anterior",
			stagedCopy: "Copia preparada",
			setAside: "Dejado de lado",
			alreadyInstalled: "Ya instalada",
			permissions: "Permisos",
			setupAddress: "Dirección de configuración",
			setupHandover: "Transferencia a la configuración",
			displaySizing: "Tamaño de pantalla y texto",
			networkAdb: "ADB por red",
			copiedDetail: "{bytes} bytes enviados; esperando la confirmación del panel",
			none: "ninguno",
			setupMissing: "no encontrada; la configuración continúa en el panel",
			webview: "WebView"
		},
		allPanels: {
			menu: "Menú",
			allPanels: "Todos los paneles",
			panelsGroup: "Paneles",
			tabOverview: "Vista general",
			tabSettings: "Ajustes",
			tabLogs: "Registros",
			logsCard: "Registros de los paneles",
			logsCardHelp: "Un destino y un nivel de registro comunes para todos los paneles, incluidos los que se añadan más adelante. Si el destino está en «Desactivado», la pestaña Registros muestra las líneas en directo solo mientras está abierta.",
			logsHelp: "Acerca de los registros del panel",
			close: "Cerrar",
			descDestination: "Dónde envía sus registros cada panel.",
			descHost: "Nombre o dirección del servidor Syslog, o la URL HTTP completa.",
			descPort: "Puerto Syslog de ese servidor.",
			descAlso: "Guardar también una copia en Home Assistant.",
			descAppLevel: "Nivel mínimo de gravedad de los mensajes de la aplicación que se envían.",
			descSystemLevel: "Nivel mínimo de gravedad de los mensajes de Android que se envían.",
			destination: "Destino",
			destinationOff: "Desactivado",
			destinationHomeAssistant: "Registro de Home Assistant",
			destinationUdp: "Syslog (UDP)",
			destinationTcp: "Syslog (TCP)",
			destinationHttp: "HTTP",
			destinationSaved: "{endpoint} ({protocol}), guardado en {panel}",
			host: "Host o URL HTTP",
			port: "Puerto",
			alsoHomeAssistant: "Escribir también en el registro de Home Assistant",
			appLevel: "Nivel de registro de la aplicación",
			systemLevel: "Nivel de registro del sistema",
			levelOff: "Desactivado",
			levelVerbose: "Detallado",
			levelDebug: "Depuración",
			levelInfo: "Información",
			levelWarning: "Advertencia",
			levelError: "Error",
			levelFatal: "Fatal",
			saving: "Guardando…",
			saved: "Guardado. Los paneles que envían registros se vuelven a conectar para aplicar el nuevo ajuste.",
			errorHost: "Introduce un host o una URL HTTP.",
			errorSaved: "Ese destino guardado ya no está disponible. Elige otro.",
			errorInvalid: "Comprueba el host, la URL y el puerto.",
			errorFailed: "Panel Assistant no ha guardado el ajuste. Inténtalo de nuevo.",
			filterPanel: "Panel",
			filterSource: "Origen",
			filterPriority: "Nivel mínimo",
			sourceAll: "Todos los orígenes",
			sourceApp: "Aplicación",
			sourceSystem: "Sistema",
			sourceConsole: "Consola del navegador",
			logsOff: "Si el destino de los registros está en «Desactivado», esta pestaña muestra las líneas en directo solo mientras está abierta. Elige un destino en Ajustes para conservarlas.",
			logsNotConnected: "{panel} no está conectado, por lo que ahora no envía registros.",
			logsNotOffered: "{panel} ejecuta una aplicación que no envía sus registros a Panel Assistant.",
			openSettings: "Cambiar en Ajustes",
			logsHint: "Líneas que Panel Assistant ha recibido de cada panel desde que se inició Home Assistant, las más recientes primero, hasta 500 por panel. No se guardan.",
			logsEmpty: "Aún no hay líneas de registro. Las nuevas líneas aparecen aquí a medida que los paneles las envían.",
			tabEntities: "Filtro de entidades",
			tabProfiles: "Perfiles",
			tabBackups: "Copias de seguridad",
			pause: "Pausar",
			resume: "Reanudar",
			clear: "Vaciar",
			follow: "Seguir nuevas líneas",
			filterText: "Filtrar líneas",
			searchCard: "Paneles conocidos por otras aplicaciones",
			searchLabel: "Buscarlos después de que se inicie Home Assistant",
			descSearch: "Una sola vez, 15 minutos después de que se inicie Home Assistant y solo mientras está inactivo, Panel Assistant comprueba los dispositivos conocidos por Fully Kiosk, Shelly, ESPHome y la aplicación Home Assistant Companion, y muestra los paneles que encuentra entre ellos en Descubiertos. No se contacta con las direcciones ya añadidas. Al abrir Añadir integración siempre se buscan estos paneles.",
			searchSaved: "Guardado.",
			descriptions: "Descripciones",
			gesturesCard: "Gestos",
			gestureAbout: "Acerca de {gesture}",
			gestureNothing: "Ninguna acción",
			gestureAdd: "Añadir un gesto",
			gestureAddDesc: "Edges, two fingers, held corners and the wave. One-finger swipes and taps stay with the dashboard's cards. Fixed on every panel: bottom edge swipe up (navigation bar), seven taps top-left (unlock) and touch to wake.",
			gestureChoose: "Elegir…",
			gestureRunsInHa: "Se ejecuta en Home Assistant con el nombre y el área de este panel.",
			gestureHelpHa: "Los scripts, las automatizaciones, las acciones de área y el evento de gesto se ejecutan en Home Assistant con el nombre del panel, su área y el gesto. Así, una misma opción funciona en todas las habitaciones.",
			gestureDiffers: "Distinto",
			gestureDiffersLine: "{panel}: {action}.",
			gestureReset: "Restablecer",
			gestureResetLabel: "Restablecer {gesture} en {panel} al valor de «Todos los paneles»",
			gestureSaved: "Guardado. Los paneles conectados aplican el ajuste ahora y los demás en cuanto se vuelvan a conectar.",
			gestureResetDone: "Restablecido. El panel vuelve a usar el ajuste de «Todos los paneles».",
			gestureErrorPanel: "El panel no está conectado, por lo que ahora no se puede restablecer su ajuste.",
			gestureErrorRefused: "El panel no ha restablecido su ajuste. Inténtalo de nuevo.",
			gestureTriggerEdgeTop: "Deslizar hacia abajo desde el borde superior",
			gestureDescEdgeTop: "Empieza a 24 dp o menos del borde superior y desliza hacia abajo.",
			gestureTriggerEdgeLeft: "Deslizar hacia dentro desde el borde izquierdo",
			gestureDescEdgeLeft: "Desliza un dedo desde el borde izquierdo.",
			gestureTriggerEdgeRight: "Deslizar hacia dentro desde el borde derecho",
			gestureDescEdgeRight: "Desliza un dedo desde el borde derecho.",
			gestureTriggerTwoLeft: "Deslizar dos dedos hacia la izquierda",
			gestureDescTwoLeft: "En cualquier punto del panel de control.",
			gestureTriggerTwoRight: "Deslizar dos dedos hacia la derecha",
			gestureDescTwoRight: "En cualquier punto del panel de control.",
			gestureTriggerTwoUp: "Deslizar dos dedos hacia arriba",
			gestureDescTwoUp: "En cualquier punto del panel de control.",
			gestureTriggerTwoDown: "Deslizar dos dedos hacia abajo",
			gestureDescTwoDown: "En cualquier punto del panel de control.",
			gestureTriggerTwoDoubleTap: "Doble toque con dos dedos",
			gestureDescTwoDoubleTap: "En cualquier punto del panel de control.",
			gestureTriggerHoldTopLeft: "Mantener pulsada la esquina superior izquierda",
			gestureDescHoldTopLeft: "Aproximadamente un segundo. Siete toques rápidos en ese punto siguen desbloqueando el panel de control.",
			gestureTriggerHoldTopRight: "Mantener pulsada la esquina superior derecha",
			gestureDescHoldTopRight: "Aproximadamente un segundo.",
			gestureTriggerHoldBottomLeft: "Mantener pulsada la esquina inferior izquierda",
			gestureDescHoldBottomLeft: "Aproximadamente un segundo.",
			gestureTriggerHoldBottomRight: "Mantener pulsada la esquina inferior derecha",
			gestureDescHoldBottomRight: "Aproximadamente un segundo.",
			gestureTriggerWave: "Pasar la mano con la pantalla apagada",
			gestureDescWave: "Pasa la mano por delante del panel con la pantalla apagada. Solo en paneles con sensor de proximidad.",
			gestureGroupNavigation: "Navegación",
			gestureGroupDashboards: "Paneles de control",
			gestureGroupScreen: "Pantalla",
			gestureGroupPanel: "Panel",
			gestureGroupCameras: "Cámaras",
			gestureGroupAssist: "Assist",
			gestureGroupScripts: "Scripts",
			gestureGroupAutomations: "Automatizaciones",
			gestureGroupArea: "Área de este panel",
			gestureGroupHomeAssistant: "Home Assistant",
			gestureGroupMedia: "Multimedia",
			gestureTargetDashboards: "Abrir {name}",
			gestureTargetCameras: "Mostrar {name}",
			gestureTargetScripts: "Ejecutar {name}",
			gestureTargetAutomations: "Lanzar {name}",
			gestureActionBack: "Atrás",
			gestureActionNextView: "Vista siguiente",
			gestureActionPreviousView: "Vista anterior",
			gestureActionDefaultDashboard: "Panel de control predeterminado",
			gestureActionReload: "Volver a cargar la página",
			gestureActionSearch: "Búsqueda rápida",
			gestureActionWake: "Encender la pantalla",
			gestureActionScreenOff: "Apagar la pantalla",
			gestureActionScreensaver: "Iniciar o detener el salvapantallas",
			gestureActionBrightnessUp: "Subir el brillo",
			gestureActionBrightnessDown: "Bajar el brillo",
			gestureActionNavbar: "Mostrar la barra de navegación",
			gestureActionSettings: "Abrir la configuración del panel",
			gestureActionLauncher: "Lanzador de aplicaciones",
			gestureActionLock: "Bloquear o desbloquear el panel de control",
			gestureActionGuide: "Mostrar la guía de gestos",
			gestureActionAssist: "Iniciar Assist",
			gestureActionAssistStop: "Detener Assist",
			gestureActionAreaLightsOff: "Apagar las luces de esta área",
			gestureActionAreaLightsOn: "Encender las luces de esta área",
			gestureActionEvent: "Enviar un evento de gesto",
			gestureActionPlayPause: "Reproducir o pausar el contenido multimedia de este panel"
		},
		entityFilter: /* @__PURE__ */ JSON.parse("{\"liveUnavailable\":\"Las actualizaciones en directo no están disponibles. Los datos mostrados pueden estar desactualizados. Recarga para volver a conectar.\",\"prototype\":\"Development\",\"notice\":\"v1.1 development. Each manual choice is stored in the authoritative dashboard document immediately. Stored choices do not change panel entity filters. Earlier preview choices are not imported.\",\"about\":\"Acerca de las elecciones guardadas\",\"details\":\"Detalles del panel de control\",\"title\":\"Filtro de entidades del servidor\",\"dashboard\":\"Panel de control\",\"findings\":\"Hallazgos\",\"findingsHelp\":\"«Marcar como revisado» registra la revisión de este tipo de hallazgo en esta vista. «Aprobar» guarda una lista finita de las entidades que coinciden con el selector en los datos del panel de control. «Restablecer» elimina el registro de revisión y revoca la aprobación de este selector. Los filtros de entidades de los paneles no cambian.\",\"noFindings\":\"Este análisis no produjo hallazgos. Esto no demuestra que estén cubiertas todas las entidades que pueda consultar un panel de control.\",\"entities\":\"Entidades\",\"search\":\"Buscar en esta página\",\"entityId\":\"ID de entidad\",\"addPin\":\"Fijar entidad\",\"entitiesHelp\":\"Cada cambio de modo se guarda de inmediato. «Automático» elimina una inclusión o exclusión manual. «Fijada» guarda una inclusión y «Excluida» guarda una exclusión. Marca varias entidades para cambiarlas en una sola operación. La selección se conserva al cambiar de página. Puedes fijar un ID de entidad que Home Assistant conozca aunque la entidad no tenga un estado actual. La búsqueda solo filtra esta página.\",\"noEntities\":\"No hay entidades que coincidan.\",\"previous\":\"Anterior\",\"next\":\"Siguiente\",\"automatic\":\"Automático\",\"pinned\":\"Fijada\",\"excluded\":\"Excluida\",\"invalidEntity\":\"Introduce un ID de entidad en minúsculas, como light.kitchen, de hasta 255 caracteres.\",\"conflict\":\"Las elecciones guardadas cambiaron en otro lugar. Vuelve a cargar el panel de control antes de elegir otra vez una acción.\",\"unknownDashboard\":\"Este panel de control ya no está disponible. Vuelve a cargar la lista de paneles de control.\",\"confirmationRequired\":\"La exclusión requiere un análisis actualizado del panel de control. Si este hace referencia a la entidad, también se necesita una confirmación actual de la exclusión. Vuelve a cargar los datos antes de intentarlo otra vez.\",\"unavailable\":\"El análisis actual del panel de control no está disponible. No se pueden guardar exclusiones ni aprobaciones de selectores. Vuelve a cargar los datos para actualizar la información disponible.\",\"invalidEdit\":\"Panel Assistant no ha permitido guardar esta elección. Revísala y vuelve a intentarlo.\",\"failed\":\"Panel Assistant no ha podido completar esta solicitud. Vuelve a cargar los datos antes de intentarlo otra vez.\",\"excludeConfirm\":\"El panel de control guardado hace referencia a {entity}. ¿Guardar una exclusión para esta entidad? Los filtros de entidades de los paneles no cambian.\",\"loading\":\"Cargando los datos guardados del panel de control…\",\"noDashboards\":\"No hay paneles de control disponibles.\",\"saving\":\"Guardando la elección…\",\"saved\":\"Se ha guardado la elección manual. Los filtros de entidades de los paneles no han cambiado.\",\"configReference\":\"Referencia del panel de control\",\"candidate\":\"Candidata\",\"manual\":\"Elección manual guardada\",\"modeFor\":\"Modo de {entity}\",\"page\":\"{first}–{last} de {total}\",\"summary\":\"Referencias del panel de control: {static} · candidatas: {candidates} · fijaciones guardadas: {pins} · exclusiones guardadas: {exclusions}\",\"analyzedAt\":\"Analizado el {time} · revisión {revision}\",\"notAnalyzed\":\"Este panel de control aún no se ha analizado.\",\"findingSource\":\"Vista: {view} · {source}\",\"findingSize\":\"Tamaño: {size}\",\"findingLimit\":\"Tamaño: {size} · límite: {limit}\",\"reload\":\"Recargar\",\"snapshotChanged\":\"Los datos del panel de control cambiaron al pasar de página. Vuelve a cargarlos antes de continuar.\",\"staleIncarnation\":\"Este panel de control ha sido reemplazado. Vuelve a cargar los datos antes de elegir otra vez una acción.\",\"unknownEntity\":\"Home Assistant no conoce este ID de entidad. Los modos «Fijada» y «Excluida» requieren un estado actual o una entrada en el registro de entidades.\",\"storageError\":\"Panel Assistant no ha podido confirmar que los datos se hayan guardado. Vuelve a cargarlos para comprobar las elecciones guardadas.\",\"unauthorized\":\"Se requiere acceso de administrador. Vuelve a cargar los datos después de recuperar el acceso.\",\"observed\":\"Observada\",\"refreshed\":\"Se han vuelto a cargar los datos guardados del panel de control. Los filtros de entidades de los paneles no han cambiado.\",\"findingAcknowledge\":\"Marcar como revisado\",\"findingAccept\":\"Aprobar\",\"findingRestore\":\"Restablecer\",\"findingAcknowledged\":\"Revisado\",\"findingAccepted\":\"Aprobado\",\"findingStale\":\"Aprobación desactualizada\",\"findingAbsent\":\"Ya no está presente\",\"findingPending\":\"Sin decisión guardada\",\"findingAcceptConfirm\":\"¿Guardar la aprobación de las entidades de este selector ({size} en total, {source})? Esto cambia los datos guardados del panel de control. Los filtros de entidades de los paneles no cambian.\",\"findingSaved\":\"Se ha guardado la decisión sobre el hallazgo. Los filtros de entidades de los paneles no han cambiado.\",\"findingChanged\":\"Este hallazgo ha cambiado o ya no está disponible. Vuelve a cargar los datos antes de elegir otra vez una acción.\",\"findingNotAcceptable\":\"No se puede aprobar este hallazgo. Vuelve a cargar los datos para revisar el análisis actual.\",\"findingConfirmationRequired\":\"La aprobación requiere un análisis actualizado del panel de control y una confirmación correspondiente a ese análisis. Vuelve a cargar los datos antes de intentarlo otra vez.\",\"retiredTitle\":\"Paneles de control archivados\",\"retiredLoad\":\"Cargar el catálogo de documentos archivados\",\"retiredHelp\":\"Consulta las fijaciones anteriores de entidades. Si las incorporas, se añadirán al documento actual del mismo panel de control. Las exclusiones actuales siguen teniendo prioridad. Las exclusiones archivadas y las decisiones sobre hallazgos no se copian. Los filtros de entidades de los paneles no cambian.\",\"retiredEmpty\":\"No hay documentos archivados.\",\"retiredInspect\":\"Consultar fijaciones\",\"retiredAt\":\"Archivado: {time} · instancia {incarnation}\",\"retiredCounts\":\"Fijaciones archivadas: {pins} · exclusiones archivadas: {exclusions}\",\"retiredNoPins\":\"Este documento archivado no contiene fijaciones de entidades.\",\"retiredAdopt\":\"Incorporar fijaciones archivadas\",\"retiredTargetRequired\":\"Selecciona el documento actual de este panel de control para incorporar sus fijaciones archivadas.\",\"retiredConfirm\":\"¿Incorporar todas las fijaciones archivadas de {dashboard} (instancia {incarnation}) a su documento actual ({pins} en total)? Las exclusiones actuales siguen teniendo prioridad. Las exclusiones archivadas y las decisiones sobre hallazgos no se copian. Los filtros de entidades de los paneles no cambian.\",\"retiredSaved\":\"Fijaciones guardadas: {added} · entidades que ya estaban fijadas: {already} · omitidas por exclusiones actuales: {skipped}. Los filtros de entidades de los paneles no han cambiado.\",\"retiredNotFound\":\"Este documento archivado ya no está disponible. Vuelve a cargar los documentos archivados.\",\"retirementPending\":\"El archivado aún no ha terminado. Todavía no se pueden incorporar las fijaciones. Vuelve a cargar los datos cuando termine el archivado.\",\"retiredInvalid\":\"No se ha podido validar este documento archivado. Sus fijaciones no se pueden incorporar.\",\"retiredAttribution\":\"Elección anterior «{mode}» · {actor} · {time}\",\"activateExclusion\":\"Activar exclusión\",\"inactiveLabel\":\"Exclusión inactiva · {reason} · {time}\",\"inactiveUnknown\":\"Exclusión inactiva · detalles no disponibles\",\"inactivePanelConflict\":\"Conflicto con un panel\",\"inactivePreviouslyServed\":\"El servidor ya había prestado servicio a este panel\",\"inactiveUnverifiedImport\":\"La exclusión importada requiere revisión\",\"inactiveConfirm\":\"¿Activar la exclusión inactiva de {entity} en {dashboard}? Motivo anterior: {reason} · {time}. {impact} La activación quita cualquier fijación actual de esta entidad. Se guarda una exclusión activa. Los filtros de entidades de los paneles no cambian.\",\"inactiveStaticImpact\":\"La configuración actual del panel de control hace referencia a esta entidad. La activación excluye esa referencia de los datos guardados del panel de control.\",\"inactiveSaved\":\"Se ha activado y guardado la exclusión. Los filtros de entidades de los paneles no han cambiado.\",\"inactiveChanged\":\"Esta exclusión inactiva ha cambiado o ya no está disponible. Vuelve a cargar los datos antes de activarla.\",\"inactiveConfirmationRequired\":\"La activación requiere la intención de exclusión inactiva vigente y una confirmación para el panel de control. Vuelve a cargar los datos antes de intentarlo otra vez.\",\"inactiveCount\":\"Exclusiones inactivas: {count}\",\"retiredRemove\":\"Eliminar registro archivado\",\"retiredRemoveHelp\":\"Elimina definitivamente este registro archivado. El panel de control actual y los filtros de entidades de los paneles no cambian.\",\"retiredRemoveConfirm\":\"¿Eliminar definitivamente el registro archivado de {dashboard} (instancia {incarnation})? Se eliminarán los datos de ese registro sobre las entidades fijadas, las exclusiones y las decisiones relativas a los hallazgos. Esta acción no se puede deshacer. El panel de control actual y los filtros de entidades de los paneles no cambian.\",\"retiredRemoved\":\"Se ha eliminado el registro archivado.\",\"retiredRemovalMarker\":\"Eliminación pendiente · {actor} · {time}\",\"retiredRemoveRetry\":\"Reintentar la eliminación\",\"retiredRemovalPending\":\"La eliminación de este registro archivado está pendiente. Recarga la vista, carga el catálogo y selecciona «Reintentar la eliminación». Por ahora no se puede consultar el registro ni incorporar sus entidades fijadas.\",\"statusUnavailable\":\"No disponible\",\"documentTitle\":\"Título del panel de control: {title}\",\"documentKey\":\"Clave del panel de control: {key}\",\"registrationStatus\":\"Registro: {status}\",\"registrationRegistered\":\"Registrado\",\"registrationMissing\":\"Ausente\",\"registrationReplaced\":\"Reemplazado\",\"observedCount\":\"Observaciones conservadas: {count}\",\"clearObserved\":\"Borrar observaciones del aprendizaje\",\"clearObservedConfirm\":\"¿Borrar todas las observaciones del aprendizaje de {dashboard} ({count} en total)? Se conservan los datos de diagnóstico sin procesar y las elecciones manuales. Esta acción no se puede deshacer. Los filtros de entidades de los paneles no cambian.\",\"observedCleared\":\"Se han borrado las observaciones del aprendizaje. Se han conservado los datos de diagnóstico sin procesar y las elecciones manuales. Los filtros de entidades de los paneles no han cambiado.\",\"reportDay\":\"Día de informe {day}\",\"lastChange\":\"Último cambio del conjunto de entidades del documento: {time} · añadidas: {added} · retiradas: {removed} · {reasons}\",\"discoveryTitle\":\"Cómo se encuentran las entidades\",\"discoveryHelp\":\"Panel Assistant encuentra en tres lugares las entidades que usa este panel de control. Cada línea indica cuándo se encontró algo por última vez en el lugar correspondiente.\",\"discoveryServer\":\"Configuración del panel de control · Última lectura: {time}. Entidades encontradas: {count}. La configuración se lee al guardar el panel de control y al menos una vez por hora.\",\"discoveryServerNever\":\"Configuración del panel de control · Aún no se ha leído.\",\"discoveryPanel\":\"Informes de los paneles · Entidades notificadas: {count}. Último informe: {time}. Entidades añadidas automáticamente al filtro porque un panel las necesitaba: {added}. Entidades fuera del filtro: {outside}.\",\"discoveryPanelNone\":\"Informes de los paneles · Ningún panel ha enviado informes sobre este panel de control en los últimos 30 días.\",\"discoveryBrowser\":\"Editor de paneles de control y navegadores · Entidades observadas: {count}. Última observación: {time}. De ellas, fuera del filtro: {outside}.\",\"discoveryBrowserNone\":\"Editor de paneles de control y navegadores · No se supervisan. Panel Assistant no añade ningún script a las páginas de Home Assistant, así que no detecta entidades mientras editas un panel de control. Al guardarlo, se inicia la lectura de la configuración descrita arriba.\",\"lastChangeUnavailable\":\"Último cambio del conjunto de entidades del documento: {status}\",\"coverageStatus\":\"Cobertura: {status}\",\"coverageUnqualified\":\"Sin confirmar\",\"panelConvergence\":\"Convergencia en los paneles: {status}\",\"bulkPin\":\"Fijar la selección\",\"bulkAutomatic\":\"Poner la selección en modo automático\",\"bulkExclude\":\"Excluir la selección\",\"bulkSelectFirst\":\"Selecciona primero al menos una entidad.\",\"bulkInactive\":\"Entidades seleccionadas con una exclusión pendiente de activar: {count}. Activa la exclusión en su fila o desmarca la entidad.\",\"bulkExcludeConfirmOne\":\"¿Guardar una exclusión para {count} entidad seleccionada? Los filtros de entidades de los paneles no cambian.\",\"bulkExcludeConfirmOther\":\"¿Guardar exclusiones para {count} entidades seleccionadas? Los filtros de entidades de los paneles no cambian.\",\"bulkExcludeReferenced\":\"El panel de control guardado hace referencia a {count} de ellas.\",\"bulkSaved\":\"Se han cambiado y guardado en una sola operación {changed} de {requested} elecciones manuales. Los filtros de entidades de los paneles no cambian.\",\"bulkSavedSkippedOne\":\"Se han cambiado y guardado en una sola operación {changed} de {requested} elecciones manuales. Se ha dejado 1 fila como estaba porque Home Assistant no tiene ninguna entidad con ese nombre. Los filtros de entidades de los paneles no cambian.\",\"bulkSavedSkippedOther\":\"Se han cambiado y guardado en una sola operación {changed} de {requested} elecciones manuales. Se han dejado {skipped} filas como estaban porque Home Assistant no tiene entidades con esos nombres. Los filtros de entidades de los paneles no cambian.\",\"selectedNone\":\"Ninguna entidad seleccionada\",\"selectedOne\":\"{count} entidad seleccionada\",\"selectedOther\":\"{count} entidades seleccionadas\",\"selectPage\":\"Seleccionar todas las entidades mostradas\",\"selectEntity\":\"Seleccionar {entity}\",\"columnEntity\":\"Entidad\",\"columnChanges\":\"Cambios\",\"columnBytes\":\"Datos\",\"columnPeriod\":\"Última hora / últimas 24 h\",\"columnReason\":\"Motivo\",\"columnLastRead\":\"Última lectura\",\"columnMode\":\"Modo\",\"notRecorded\":\"No registrado\",\"volumeNote\":\"Las columnas «Cambios» y «Datos» usan el registrador de Home Assistant. Muestran los cambios de estado de la entidad registrados durante la última hora y las últimas 24 horas, así como el tamaño del estado y los atributos incluidos en esos cambios. Estas cifras estiman lo que recibe un panel suscrito a la entidad. El verde, el ámbar y el rojo marcan los tercios inferior, intermedio y superior de las entidades de este panel de control. Al recargar se consultan cifras más recientes. Home Assistant las calcula como máximo una vez cada cinco minutos.\",\"volumeUnavailable\":\"No se muestran valores de «Cambios» ni «Datos» porque el registrador de Home Assistant no está en funcionamiento.\",\"lastReadReportDay\":\"Última lectura: {day}\"}"),
		profiles: /* @__PURE__ */ JSON.parse("{\"title\":\"Perfiles de hardware\",\"note\":\"Los perfiles compartidos actualizan automáticamente los paneles asignados al guardarse. Los paneles sin conexión se actualizan al reconectarse. Los perfiles incluidos no cambian; edite una copia para personalizarlos. Para recuperar un panel, use la sección «Migración y recuperación» más abajo.\",\"about\":\"Acerca de los perfiles de hardware\",\"library\":\"Perfiles e historial de revisiones\",\"librarySize\":\"YAML almacenado: {size}\",\"delete\":\"Eliminar revisión\",\"deleteConfirm\":\"¿Eliminar permanentemente esta revisión de «{profile}» de la biblioteca de Home Assistant? Las copias de los paneles se conservan. Es posible que algún panel siga necesitando la copia de la biblioteca para recuperarse.\",\"deleted\":\"Revisión eliminada de la biblioteca.\",\"new\":\"Nuevo perfil\",\"fork\":\"Editar una copia\",\"discard\":\"Descartar cambios\",\"yaml\":\"YAML del perfil (pega YAML para importar)\",\"save\":\"Guardar perfil\",\"target\":\"Panel de destino\",\"inspect\":\"Actualizar el estado del panel\",\"preview\":\"Validar para el panel\",\"deliver\":\"Enviar al panel\",\"panelProfiles\":\"Perfiles de este panel\",\"capture\":\"Copiar la revisión del panel a la biblioteca\",\"activate\":\"Activar la revisión de la biblioteca (reiniciar la aplicación)\",\"chooseProfile\":\"Elija un perfil o una revisión\",\"choosePanel\":\"Elige un panel\",\"stock\":\"Incluido\",\"custom\":\"Personalizado\",\"offline\":\"sin conexión\",\"stockHelp\":\"Las revisiones incluidas no se modifican. Al editarlas se guarda una revisión personalizada.\",\"customHelp\":\"Editar la última revisión actualiza todos los paneles que la siguen. Al guardar se conservan las revisiones anteriores que algún panel pueda necesitar.\",\"unsaved\":\"Cambios sin guardar. «Comprobar» los prueba sin guardarlos. Al guardar un perfil compartido se actualizan los paneles que lo usan.\",\"keepDraft\":\"Guarde o descarte los cambios antes de elegir otro perfil.\",\"forkHelp\":\"Edite y guarde un perfil personalizado independiente. Los paneles que siguen el original mantienen su perfil actual.\",\"failed\":\"La operación ha fallado. Actualiza y vuelve a intentarlo.\",\"working\":\"En curso…\",\"saved\":\"Perfil guardado en la biblioteca.\",\"refreshed\":\"Estado del panel actualizado.\",\"validated\":\"Se ha recibido el resultado de la validación. Revisa los detalles antes de enviarlo.\",\"delivered\":\"Revisión enviada. Se ha conservado el perfil actual del panel.\",\"activationRequested\":\"Activación solicitada. Actualiza el estado después de que la aplicación se reinicie para verificar la revisión activa.\",\"refused\":\"El panel no ha completado esta operación. Revisa los detalles.\",\"activationState\":\"Estado de activación\",\"active\":\"Perfil activo\",\"reportedProfile\":\"Perfil comunicado\",\"reload\":\"Recargar biblioteca y asignaciones\",\"profileType\":\"Tipo de panel incluido\",\"chooseType\":\"Elige un tipo de panel\",\"assignType\":\"Usar perfil como predeterminado compartido del tipo\",\"clearType\":\"Borrar valor predeterminado compartido del tipo\",\"assignPanel\":\"Usar perfil para este panel\",\"clearPanel\":\"Borrar excepción del panel\",\"storedAssignments\":\"Asignaciones guardadas (la excepción del panel tiene prioridad)\",\"desired\":\"Perfil deseado\",\"assignmentSaved\":\"Asignación guardada. Los paneles asignados se actualizarán automáticamente.\",\"offlineDesired\":\"Panel sin conexión. Su asignación guardada se conserva y se aplicará al reconectarse. El perfil en ejecución aún no está confirmado.\",\"reconcile\":\"Transferir la revisión asignada a este panel\",\"reconcileResult\":\"Resultados de entrega recibidos. Los paneles asignados también se actualizan automáticamente; compruebe el estado de ejecución confirmado a continuación.\",\"migrate\":\"Copiar inventario del panel a la biblioteca\",\"migration\":\"Actualizar comprobante de copia\",\"migrationComplete\":\"Copia completa del inventario exportado.\",\"migrationIncomplete\":\"Copia incompleta. Las revisiones locales conservadas y las referencias de recuperación se indican abajo.\",\"migrationBound\":\"La captura conserva las revisiones originales y las referencias de recuperación. Una configuración efectiva idéntica puede compartir un perfil administrado. Este comprobante no es una copia de seguridad completa ni permite eliminar los originales del panel.\",\"noMigration\":\"No hay comprobante de copia del inventario para este panel.\",\"recovery\":\"Bytes de recuperación conservados\",\"chooseRecovery\":\"Elige una versión\",\"recoveryHelp\":\"Los bytes de recuperación se guardan separados de los perfiles utilizables de la biblioteca. La exportación conserva exactamente el YAML guardado; no lo valida, asigna ni activa.\",\"export\":\"Exportar YAML de recuperación exacto\",\"exported\":\"YAML de recuperación exacto exportado.\",\"storageLoading\":\"Cargando almacenamiento de perfiles…\",\"storageReady\":\"El almacenamiento de perfiles permite escritura.\",\"storageReadOnly\":\"El almacenamiento de perfiles es de solo lectura. No se puede guardar ni asignar, pero aún se pueden ver y comprobar los perfiles.\",\"storageUnreadable\":\"No se ha podido leer el almacenamiento de perfiles. Los cambios centrales están desactivados. Los perfiles incluidos que se muestran no representan una biblioteca vacía en buen estado. Recarga después de restaurar el almacenamiento.\",\"conflict\":\"La biblioteca ha cambiado. Se ha conservado tu borrador y se han actualizado las asignaciones. Revisa el estado actual y vuelve a intentar explícitamente la acción deseada.\",\"selection\":\"Selección del panel\",\"stateAssigned\":\"Revisión asignada\",\"stateUnassigned\":\"Sin asignación\",\"stateAmbiguous\":\"La asignación es ambigua: coinciden varios tipos de panel o valores predeterminados. Revisa los tipos coincidentes y los valores predeterminados compartidos; establece una excepción explícita del panel si es necesario.\",\"statePending\":\"Esperando la actualización automática del perfil\",\"stateDelivered\":\"Revisión transferida; activación sin cambios\",\"stateRefused\":\"Transferencia rechazada\",\"assignmentChanged\":\"Las asignaciones cambiaron durante la transferencia. Las transferencias completadas se conservan abajo. Las asignaciones actuales se han actualizado; revísalas antes de reintentar explícitamente.\",\"validate\":\"Validar\",\"validating\":\"Validando YAML…\",\"validationNeedsPanel\":\"Para comprobar el perfil hace falta un panel conectado. Elígelo en «Comprobar en».\",\"valid\":\"Perfil válido.\",\"incompatible\":\"El perfil no es compatible; corrige los problemas indicados.\",\"invalidProfile\":\"Perfil no válido\",\"noIssues\":\"No hay problemas de validación.\",\"notValidated\":\"Aún sin comprobar. «Comprobar» prueba este YAML en el panel sin guardarlo.\",\"yamlChanged\":\"El YAML ha cambiado. Compruébalo antes de guardar.\",\"yamlChangedIssue\":\"El YAML ha cambiado. Compruébalo de nuevo para actualizar la lista de problemas.\",\"lineColumn\":\"línea {line}:{column}\",\"deliverSection\":\"Herramientas del panel\",\"assignSection\":\"Valor predeterminado compartido del tipo\",\"assignHelp\":\"Use un perfil compartido para los paneles que coincidan con el mismo tipo incluido. Guardar los cambios actualiza automáticamente todos los paneles que siguen ese perfil.\",\"panelOverrideSection\":\"Usar un perfil diferente para un panel\",\"panelOverrideHelp\":\"Cualquier panel puede usar un perfil completo diferente. Elija el destino en Herramientas del panel y establezca su excepción. Al borrarla vuelve al perfil predeterminado compartido del tipo.\",\"effectiveTypeDefault\":\"Origen efectivo: valor predeterminado compartido del tipo\",\"effectivePanelOverride\":\"Origen efectivo: excepción del panel\",\"effectiveUnassigned\":\"Origen efectivo: sin asignación\",\"effectiveAmbiguous\":\"Origen efectivo: tipos coincidentes sin resolver\",\"effectiveUnavailable\":\"Origen efectivo: sin resolución actualizada\",\"selectAuto\":\"Usar selección automática\",\"rollback\":\"Revertir perfil\",\"selectAutoConfirm\":\"¿Usar la selección automática de perfil en {panel}? Es posible que la aplicación del panel se reinicie.\",\"rollbackConfirm\":\"¿Restaurar el último perfil funcional de {panel}? Es posible que la aplicación del panel se reinicie.\",\"automaticRecoveryUncertain\":\"Este panel no indica qué perfil usará la selección automática. El perfil predeterminado de Panel Assistant puede sustituir al elegido por el panel.\",\"centralRecoveryManaged\":\"Una asignación central o la política del perfil predeterminado puede prevalecer sobre esta acción de recuperación.\",\"recoverySection\":\"Migración y recuperación\",\"validationTitle\":\"Validación\",\"comparedActive\":\"Comparado con el activo\",\"comparePending\":\"Comprueba el YAML actual para compararlo con el perfil en uso.\",\"compareNoChanges\":\"No hay cambios semánticos respecto al perfil activo.\",\"compareUnset\":\"(sin definir)\",\"saveFollowers\":\"Guardar actualiza automáticamente {count} paneles que siguen este perfil. Los paneles sin conexión se actualizan al reconectarse.\",\"saveProfile\":\"Guardar crea la siguiente revisión de este perfil compartido. Los paneles que lo usan se actualizan automáticamente.\",\"copyHelp\":\"Esta es una copia independiente. Los paneles que siguen el original mantienen su perfil actual.\",\"openProfileFirst\":\"El perfil no está abierto en el editor. Vuelve a seleccionarlo para enviarlo.\",\"saveNew\":\"Al guardar se añade un nuevo perfil personalizado.\",\"sharedReplaced\":\"Otra persona ha cambiado o eliminado este perfil desde que lo abriste. Usa «Editar una copia» para conservar tus cambios como un perfil nuevo o «Descartar cambios» para cargar la versión actual.\",\"copyNeedsChange\":\"Este YAML ya existe como perfil personalizado. Modifique la copia antes de guardarla; los perfiles existentes y los paneles que los siguen no cambian.\",\"revisionHistory\":\"Revisión anterior (solo lectura); edite una copia para usarla por separado.\",\"followingSection\":\"Actualizaciones automáticas de perfiles\",\"followingHelp\":\"Los perfiles incluidos siguen automáticamente las actualizaciones de la distribución. Los perfiles compartidos siguen los cambios guardados. Aquí solo se muestran los paneles en espera o que requieren atención.\",\"desiredRevision\":\"Revisión deseada\",\"appliedRevision\":\"Revisión en ejecución confirmada\",\"stateOffline\":\"Esperando que el panel se reconecte\",\"stateApplying\":\"Aplicando perfil\",\"stateApplied\":\"Aplicado\",\"stateRejected\":\"Perfil rechazado; se conserva el último perfil funcional\",\"stateRolledBack\":\"Perfil revertido; se conserva el último perfil funcional\",\"stateUnsupported\":\"Los perfiles automáticos requieren actualizar la aplicación del panel\",\"stateError\":\"Error al actualizar el perfil\",\"stateUnknown\":\"Sin confirmar\",\"noFollowers\":\"No hay paneles disponibles.\",\"discoveryActive\":\"Las reglas de detección de perfiles están activas.\",\"discoveryPending\":\"Las reglas de detección de perfiles esperan iniciarse.\",\"discoveryFailed\":\"No se pudieron iniciar algunas reglas de detección de perfiles.\",\"discoverySection\":\"Detección\",\"migrationGroups\":\"Una configuración efectiva idéntica comparte un perfil. Las revisiones y los nombres originales permanecen en el comprobante.\",\"sourceRevisions\":\"Revisiones originales\",\"savedFollowing\":\"Perfil guardado. Los paneles que lo siguen se actualizan automáticamente.\",\"historical\":\"Revisión anterior\",\"editingShared\":\"Editando perfil compartido\",\"fleetHelp\":\"Empieza por los perfiles que indican tus paneles y sus asignaciones guardadas. Desactiva el interruptor para explorar el resto de la biblioteca.\",\"fleetReading\":\"Leyendo perfiles de tus paneles…\",\"fleetUnknown\":\"No se pudieron leer algunos paneles. Se desconoce qué perfil usan actualmente.\",\"fleetEmpty\":\"No se indican ni hay asignados perfiles coincidentes de la biblioteca. Desactiva el interruptor para explorar todos los perfiles o copia una revisión del panel a la biblioteca con las herramientas del panel.\",\"fleetOnlyOnPanel\":\"Esta revisión exacta solo está en el panel. Usa las herramientas del panel para copiarla a la biblioteca.\",\"fleetCount\":\"Paneles que informan: {count}\",\"usageSection\":\"Dónde se usa este perfil\",\"usageHelp\":\"Los perfiles indicados por los paneles y las asignaciones guardadas se muestran por separado. Que el hardware coincida no significa por sí solo que se esté usando un perfil.\",\"usageNone\":\"Ningún panel ha indicado este perfil.\",\"usageFollowing\":\"Siguiendo este perfil\",\"usageLastObserved\":\"Último perfil observado; uso actual sin confirmar\",\"updatesSummary\":\"Paneles inscritos: {enrolled} de {total} · actualizados: {current} · en espera: {waiting} · requieren atención: {attention}\",\"updateSource\":\"Origen de la actualización\",\"sourceSupplied\":\"Perfil incluido automáticamente\",\"sourceType\":\"Predeterminado compartido por tipo\",\"sourcePanel\":\"Excepción por panel\",\"sourceAssigned\":\"Asignación guardada\",\"sourceNotEnrolled\":\"Sin inscribir\",\"stateCurrent\":\"Actualizado\",\"runningUnknown\":\"Perfil en ejecución sin confirmar\",\"updateTarget\":\"Destino de la actualización\",\"stateNotEnrolled\":\"Sin inscribir\",\"effectiveSupplied\":\"Origen efectivo: predeterminado automático incluido\",\"viewFleetOnly\":\"Solo perfiles que usan tus paneles\",\"panelsSection\":\"Tus paneles\",\"panelsHelp\":\"Cada panel usa automáticamente el perfil de su hardware, salvo que elijas otro aquí.\",\"panelsCount\":\"Paneles: {count}\",\"panelsAttention\":\"Requieren atención: {count}\",\"panelsOffline\":\"Sin conexión: {count}\",\"columnPanel\":\"Panel\",\"columnProfile\":\"Perfil\",\"columnState\":\"Estado\",\"profileFor\":\"Perfil de {panel}\",\"automatic\":\"Automático\",\"automaticNamed\":\"Automático · {profile}\",\"everyType\":\"{profile} · todos los paneles de tipo {type}\",\"stateUpToDate\":\"Al día\",\"stateRunning\":\"En uso\",\"offlineShort\":\"Sin conexión\",\"updatesOnReconnect\":\"Se actualiza al reconectarse\",\"keptLastWorking\":\"Se conservó el último perfil que funcionaba\",\"sendAgain\":\"Volver a enviar\",\"editSection\":\"Editar un perfil\",\"profileMenu\":\"Perfil\",\"groupUsed\":\"En uso en tus paneles\",\"groupEarlier\":\"Versiones anteriores de {profile}\",\"groupCustom\":\"Otros perfiles personalizados\",\"groupSupplied\":\"Otros perfiles incluidos\",\"readOnlyVersion\":\"Versión {label} (solo lectura)\",\"usedBy\":\"Lo usan: {panels}.\",\"yamlLines\":\"YAML del perfil · líneas: {count}\",\"openFull\":\"Abrir vista completa\",\"closeFull\":\"Cerrar vista completa\",\"grip\":\"Arrastra para mostrar más líneas\",\"deleteVersion\":\"Eliminar esta versión…\",\"checkSection\":\"Comprobar en un panel\",\"checkOn\":\"Comprobar en\",\"check\":\"Comprobar\",\"checkHelp\":\"El panel prueba el perfil sin guardarlo ni usarlo.\",\"sendSection\":\"Enviar\",\"saveNothing\":\"Todavía no hay nada que guardar.\",\"tryOn\":\"Probar en {panel}\",\"tryOnHelp\":\"Cambia el perfil de {panel} a este. Los demás paneles conservan el suyo. Puedes deshacer el cambio en «Tus paneles».\",\"tryNeedsSave\":\"Guarda primero el perfil.\",\"useForType\":\"Usar en todos los paneles de tipo {type}\",\"useForTypeHelp\":\"Los paneles con este hardware que usan un perfil automático pasan a usar este perfil. Los que tienen un perfil elegido manualmente conservan el suyo.\",\"stopForType\":\"Dejar de usar en todos los paneles de tipo {type}\",\"stopForTypeHelp\":\"Esos paneles vuelven a su perfil automático.\",\"noType\":\"Abre un perfil para usarlo en todos los paneles con el hardware correspondiente.\",\"toolsSub\":\"· perfiles instalados en un panel\",\"toolsPanel\":\"Panel\",\"refresh\":\"Actualizar\",\"installedNone\":\"Este panel no tiene ningún perfil en uso ni ninguno que coincida con su hardware.\",\"installedOffline\":\"{panel} está sin conexión.\",\"installedReading\":\"Leyendo datos de {panel}…\",\"chipRunning\":\"En uso\",\"chipSwitching\":\"Cambiando a este perfil\",\"chipLastRunning\":\"Detectado en uso por última vez\",\"chipLastSwitching\":\"Último cambio en curso detectado\",\"rowAuto\":\"elegido automáticamente para este hardware\",\"rowPinned\":\"elegido para este panel\",\"rowMatches\":\"coincide con este hardware\",\"copyToLibrary\":\"Copiar a la biblioteca\",\"useThis\":\"Usar este perfil\",\"matchedOn\":\"Coincidencia en {predicates}\",\"matchPredicate\":\"{field}: {actual} (regla: {operator} «{value}»)\",\"matchProductName\":\"nombre del producto\",\"matchModel\":\"modelo\",\"matchDevice\":\"dispositivo\",\"matchEquals\":\"es igual a\",\"matchStartsWith\":\"empieza por\",\"matchContains\":\"contiene\",\"panelFacts\":\"Este panel indica que el nombre de producto es {product}, el modelo es {model} y el dispositivo es {device}. Estos datos se usan para encontrar los perfiles incluidos que coinciden.\",\"lastReply\":\"Última respuesta del panel\",\"recoveryTitle\":\"Recuperación\",\"recoverySub\":\"· si falla el perfil de un panel\",\"recoveryFor\":\"Para {panel} (seleccionado en «Comprobar en» y «Herramientas del panel»). Cada una de estas acciones puede reiniciar la aplicación del panel.\",\"goAutomatic\":\"Volver a la selección automática\",\"rollBackLast\":\"Restaurar el último perfil que funcionaba\",\"previousVersions\":\"Versiones anteriores\",\"openInEditor\":\"Abrir en el editor\",\"previousHelp\":\"Abre la versión en «Editar un perfil» como un perfil nuevo sin guardar. No cambia nada hasta que lo guardes.\",\"openedCopy\":\"Se ha abierto como un perfil nuevo sin guardar. No cambia nada hasta que lo guardes.\",\"runsProfile\":\"Usa {profile}\",\"lastRanProfile\":\"Último perfil detectado en uso: {profile}\",\"rowSelected\":\"elegido para este panel, aún no está en uso\",\"chooseTypeHelp\":\"Elige el hardware para el que se ha creado este perfil personalizado.\"}"),
		backups: {
			reclaimPending: "La limpieza de copias de seguridad del panel está pendiente.",
			reclaimCompleted: "Se completó la limpieza de copias de seguridad del panel.",
			reclaimRetained: "Los archivos de copia de seguridad locales se conservaron en el panel.",
			reclaimFailed: "No se pudo completar la limpieza de copias de seguridad del panel.",
			reclaimBytes: "Se liberaron {size} en el panel.",
			reclaimBusy: "El panel está ocupado.",
			reclaimOffline: "El panel está desconectado.",
			reclaimUnsupported: "Esta versión de la aplicación del panel no admite la limpieza.",
			reclaimChanged: "La copia de seguridad local cambió antes de la limpieza.",
			reclaimLocalRecovery: "El panel aún necesita una copia de recuperación local.",
			reclaimAmbiguous: "No se pudo verificar la copia de seguridad local.",
			reclaimDeleteFailed: "El panel no pudo eliminar la copia de seguridad local.",
			reclaimCentralUnavailable: "No se pudo verificar la copia de recuperación en Home Assistant.",
			reclaimExpired: "La solicitud de limpieza ha caducado.",
			reclaimReadOnly: "El almacenamiento del panel es de solo lectura.",
			reclaimTransferFailed: "No se pudo copiar la copia de seguridad local a Home Assistant.",
			recoveryFiles: "Archivos de recuperación manual",
			recoveryFilesHelp: "Descarga un archivo SQLite para la recuperación manual.",
			backupPinned: "Esta copia de seguridad todavía es necesaria para la limpieza de copias de seguridad del panel.",
			intro: "Panel Assistant guarda una copia de los ajustes de cada panel a diario, cada vez que cambian y antes de cada actualización de la aplicación. Puedes restaurar un panel a su estado anterior o configurar uno nuevo con la copia de seguridad de un panel antiguo.",
			loading: "Leyendo las copias de seguridad…",
			loadFailed: "No se han podido leer las copias de seguridad.",
			noPanels: "Aún no se ha añadido ningún panel.",
			removed: "Eliminado",
			removedPanelName: "{panel} (eliminado)",
			lastBackup: "Última copia de seguridad: {time} · {reason}",
			noBackups: "Aún no hay copias de seguridad",
			automaticBackupsUnavailable: "Las copias de seguridad automáticas requieren que la aplicación del panel esté conectada y pueda hacer copias sin aprobación. La opción «Hacer copia ahora» puede requerir aprobación en el panel.",
			whenBackedUp: "La primera copia de seguridad se crea en la próxima comprobación diaria. Puedes crearla ahora con «Hacer copia ahora».",
			checkStored: "Última comprobación: {time} · Los ajustes habían cambiado y se guardó una copia de seguridad.",
			checkUnchanged: "Última comprobación: {time} · No hubo cambios.",
			checkFailed: "Última comprobación: {time} · No se pudo hacer una copia de seguridad del panel.",
			notChecked: "Aún no se ha comprobado",
			spaceUsed: "Sus copias de seguridad ocupan {size}.",
			removedNote: "Se eliminó de Home Assistant el {removed}. Sus copias de seguridad se eliminarán el {due}. Hasta entonces, puedes usar cualquiera de ellas para restaurar un panel nuevo.",
			triggerScheduled: "Copia diaria",
			triggerChange: "Cambio de ajustes",
			triggerBeforeUpdate: "Antes de actualizar la aplicación",
			triggerBeforeRestore: "Antes de una restauración",
			triggerManual: "Copia manual",
			backupsOne: "1 copia de seguridad guardada",
			backupsMany: "{count} copias de seguridad guardadas",
			appBuild: "Compilación {build} de la aplicación",
			backUpNow: "Hacer copia ahora",
			backingUp: "Haciendo una copia de seguridad…",
			backedUp: "Copia de seguridad guardada.",
			backUpFailed: "No se ha podido hacer una copia de seguridad del panel. Debe estar conectado a Home Assistant.",
			download: "Descargar",
			downloadFailed: "No se ha podido descargar la copia de seguridad.",
			restore: "Restaurar…",
			delete: "Eliminar",
			deleteConfirm: "¿Quieres eliminar la copia de seguridad del {time}? Esta acción no se puede deshacer.",
			deleted: "Copia de seguridad eliminada.",
			deleteFailed: "No se ha podido eliminar la copia de seguridad.",
			notKept: "Esa copia de seguridad ya no está disponible.",
			fromAnother: "Restaurar desde otro panel",
			fromAnotherHelp: "Si este panel sustituye a otro, puedes configurarlo con la copia de seguridad del panel antiguo.",
			chooseBackup: "Elige una copia de seguridad",
			restoreTitle: "¿Restaurar {panel} a partir de su copia de seguridad del {time}?",
			restoreTitleOther: "¿Restaurar {panel} a partir de la copia de seguridad de {source} del {time}?",
			previewing: "Consultando a {panel} qué cambios aplicaría esta copia de seguridad…",
			previewNoSummary: "El panel no ha proporcionado un resumen de los cambios.",
			previewSettings: "Ajustes que se restaurarían: {count}",
			previewProfiles: "Perfiles del panel que se restaurarían: {count}",
			previewWakeWords: "Palabras de activación que se restaurarían: {count}",
			previewCompanion: "Se restauraría la sesión iniciada en la aplicación Home Assistant Companion.",
			previewSkipped: "Se omite lo siguiente porque no se aplica a este panel: {items}",
			previewRestart: "El panel se reiniciará para finalizar.",
			previewStateUnavailable: "No se ha podido leer parte del estado guardado en esta copia de seguridad, así que esa parte quedará tal como está.",
			restoreSafety: "Antes de restaurar, Panel Assistant guarda una copia de seguridad del estado actual de {panel} para que puedas deshacer la operación.",
			restoreNow: "Restaurar ahora",
			cancel: "Cancelar",
			close: "Cerrar",
			restoring: "Haciendo una copia de seguridad de {panel} antes de restaurarlo…",
			restoreStarted: "{panel} está restaurando la copia de seguridad.",
			restoreNotBackedUp: "No se ha podido hacer una copia de seguridad previa del panel, así que no se ha restaurado nada.",
			restoreRefused: "El panel no ha restaurado la copia de seguridad: {reason}",
			restoreFailed: "No se ha podido iniciar la restauración. No se ha cambiado nada.",
			notConnected: "El panel debe estar conectado a Panel Assistant para restaurar la copia. No se ha cambiado nada.",
			panelBusy: "El panel está ocupado con otra operación, como una actualización. No se ha cambiado nada. Vuelve a intentarlo cuando termine.",
			previewFailed: "El panel no ha podido mostrar una vista previa de esta copia de seguridad. No se ha cambiado nada. El panel debe estar conectado a Home Assistant."
		},
		overview: {
			empty: "Todavía no hay paneles vinculados a Home Assistant.",
			summaryPanels: "{count} paneles",
			summaryPanelsOne: "{count} panel",
			summaryOnline: "{count} en línea",
			summaryAttention: "{count} requieren atención",
			summaryAttentionOne: "{count} requiere atención",
			summaryRestarting: "{count} reiniciándose",
			summaryOffline: "{count} sin conexión",
			statusOnline: "En línea",
			statusConnected: "Conectado",
			statusAttention: "Requiere atención",
			statusOffline: "Sin conexión",
			statusNotLoaded: "Sin cargar",
			statusRestarting: "Reiniciando",
			status_another_home_assistant: "Sesión iniciada en otro Home Assistant",
			status_cannot_reach_home_assistant: "No se puede conectar con Home Assistant",
			status_certificate_untrusted: "El panel no confía en el certificado de Home Assistant",
			status_not_signed_in: "Sesión no iniciada en Home Assistant",
			restart_update: "Actualizando · disponible en aproximadamente un minuto",
			restart_settings: "Aplicando ajustes · disponible en breve",
			restart_recovery: "Recuperando · disponible en breve",
			restart_reboot: "Reiniciando el sistema · disponible en aproximadamente un minuto",
			repairOpen: "Hay una reparación pendiente para este panel",
			moreRepairs: "{text} (+{count} más)",
			fix: "Resolver",
			app: "App",
			update: "actualización {version}",
			updateOpen: "Abrir esta actualización para instalarla",
			address: "Dirección",
			up: "Tiempo activo",
			lastSeen: "Último contacto",
			ago: "hace {time}",
			cpu: "CPU",
			memory: "Memoria",
			soc: "SoC",
			wifi: "Wi-Fi",
			screen: "Pantalla",
			brightness: "Brillo",
			off: "apagada",
			dashboard: "Panel de control",
			dashboardTitle: "Muestra el panel de control o lo vuelve a cargar si ya está visible",
			identify: "Identificar",
			identifying: "Identificando…",
			view: "Ver y controlar",
			viewOnly: "Ver",
			reboot: "Reiniciar",
			rebootNow: "Reiniciar ahora",
			cancel: "Cancelar",
			failed: "No se pudo contactar con {panel}. No se cambió nada.",
			whyOffline: "Los controles volverán a estar disponibles cuando el panel se vuelva a conectar.",
			whyRestarting: "Los controles volverán a estar disponibles cuando el panel vuelva a estar operativo.",
			whyNoSession: "Los controles volverán a estar disponibles cuando el panel se conecte a Panel Assistant.",
			refresh: "↻ Actualizar",
			close: "Cerrar",
			back: "← Atrás",
			launcher: "Inicio de Android",
			androidSettings: "Ajustes de Android",
			capturing: "Capturando la pantalla…",
			tapHint: "Haz clic en la imagen para tocar ese punto en el panel.",
			viewOnlyHint: "Este panel puede mostrar su pantalla, pero no admite toques remotos.",
			shotFailed: "El panel no envió ninguna captura de pantalla. Prueba a seleccionar «Actualizar».",
			sendingTap: "Enviando toque…",
			tapDone: "Toque enviado. Captura de pantalla actualizada.",
			tapUnknown: "Se desconoce el resultado del toque. Capturando la pantalla…",
			tapUnknownDone: "Se desconoce el resultado del toque. Esta es la pantalla actual del panel.",
			sending: "Enviando…",
			sentShort: "Enviado.",
			sent: "Enviado. Capturando la pantalla…",
			sentDone: "Enviado. Captura de pantalla actualizada.",
			commandFailed: "El panel no ejecutó la orden. No se cambió nada."
		}
	},
	fr: {
		sidebar: {
			reportOpen: "Envoyer au développeur",
			reportDisclosure: "L’envoi transmet au développeur les informations sur le panneau et ses avertissements récents, s’ils sont disponibles, par l’intermédiaire d’un service d’assistance privé.",
			reportPreview: "Aperçu du rapport",
			reportCopy: "Copier le rapport",
			reportReference: "Référence du rapport",
			reportCopyReference: "Copier la référence",
			reportClose: "Fermer",
			reportSend: "Envoyer",
			reportLoading: "Préparation du rapport…",
			reportSending: "Envoi du rapport…",
			reportSent: "Rapport envoyé.",
			reportRefresh: "Le rapport n’est plus disponible. Fermez puis rouvrez cette boîte de dialogue pour l’actualiser.",
			reportLoadFailed: "Impossible de préparer le rapport. Fermez puis rouvrez cette boîte de dialogue pour réessayer.",
			reportSendFailed: "Impossible d’envoyer le rapport. Sélectionnez « Envoyer » pour réessayer.",
			reportCopied: "Copié dans le presse-papiers.",
			reportSelected: "Le texte est sélectionné. Utilisez la commande de copie de votre appareil.",
			title: "Panel Assistant",
			versionLabel: "{version}, build {build}",
			menu: "Ouvrir la navigation",
			choosePanel: "Panneau",
			more: "Plus d’options",
			addPanel: "Ajouter un panneau",
			integrationSettings: "Paramètres de l’intégration",
			device: "Appareil Home Assistant de ce panneau",
			showDevice: "Afficher l’appareil",
			github: "GitHub",
			unreachable: "injoignable",
			connectionDetails: "Détails de la connexion",
			connectionPoll: "Dernier contrôle de disponibilité réussi : {time} ({age}).",
			connectionNoPoll: "Aucun contrôle de disponibilité réussi n’a été enregistré.",
			connectionSessionUp: "Le panneau a une session active avec Home Assistant.",
			connectionSessionDown: "Le panneau n’a pas de session active avec Home Assistant.",
			connectionAttempt: "Home Assistant a testé l’adresse {address} : {outcome}.",
			connectionNoAttempt: "Aucun contrôle direct de disponibilité n’a été enregistré pour l’adresse actuelle.",
			connectionSeconds: "il y a {count} s",
			connectionMinutes: "il y a {count} min",
			connectionHours: "il y a {count} h",
			connectionDays: "il y a {count} j",
			connectionTimeout: "le délai d’attente du contrôle de disponibilité a expiré",
			connectionRefused: "la connexion a été refusée",
			connectionTls: "la connexion sécurisée a échoué",
			connectionDns: "l’adresse n’a pas pu être résolue",
			connectionInvalid: "le contrôle de disponibilité a reçu une réponse non valide",
			connectionIdentity: "l’appareil qui a répondu ne correspond pas à ce panneau",
			connectionFailed: "le contrôle de disponibilité a échoué",
			connectionAnswered: "le panneau a répondu au contrôle de disponibilité",
			restarting: "Redémarrage ({reason})",
			restartingNext: "Ce panneau reviendra automatiquement. Il n’est pas nécessaire d’actualiser la page.",
			not_loaded: "non chargé",
			opening: "Ouverture de {panel}…",
			loadingHint: "Un instant",
			empty: "Aucun panneau n’est encore rattaché.",
			failed: "Impossible d’ouvrir le panneau. Une nouvelle tentative aura lieu sous peu.",
			admin: "Un administrateur doit ouvrir cette page.",
			unreachableBody: "Home Assistant ne peut pas joindre ce panneau pour le moment.",
			notLoadedBody: "Ce panneau n’est pas chargé dans Home Assistant.",
			closed: "Ce panneau a été fermé.",
			frameTitle: "Interface du panneau",
			picklesStory: "Pickles le panda s’est échappé et sème la pagaille. Il est lent et têtu, il faudra donc peut-être un moment pour le ramener.",
			unreachableNext: "Vérifiez que le panneau est allumé et connecté à votre réseau.",
			notLoadedNext: "Ouvrez les paramètres de l’intégration pour vérifier la connexion de ce panneau.",
			failedNext: "Patientez pendant la nouvelle tentative, ou choisissez un autre panneau.",
			closedNext: "Choisissez un autre panneau, ou attendez que celui-ci se reconnecte.",
			pillOpening: "Ouverture",
			pillUnreachable: "Injoignable",
			pillNotLoaded: "Non chargé",
			pillRetrying: "Nouvel essai",
			pillClosed: "Fermé"
		},
		updateIndicator: {
			updateStatus: "Mises à jour de Panel Assistant",
			updatePrereleaseOn: "Les préversions sont activées.",
			updatePrereleaseOff: "Les préversions sont désactivées.",
			updatePrereleaseDisabled: "Dans la section Entités désactivées de la page de l’appareil HACS, ouvrez Préversion. Dans ses paramètres, activez l’option Activé et sélectionnez Mettre à jour. Lorsque l’interrupteur Préversion apparaît, activez-le.",
			updatePrereleaseUnknown: "L’état des préversions est indisponible.",
			updateOpenStore: "Ouvrir les paramètres de la boutique",
			updateOpenHacsDevice: "Ouvrir l’appareil HACS",
			updateAvailable: "Panel Assistant {version} est disponible",
			updateInstalling: "Installation de Panel Assistant {version}…",
			updateCurrent: "Vous avez la version {version}.",
			updateNotes: "Notes de version",
			updateInstall: "Installer…",
			updateRestartTitle: "Redémarrez Home Assistant pour terminer la mise à jour",
			updateRestartDetail: "La version {installed} est installée. La version {loaded} reste active jusqu’au redémarrage de Home Assistant.",
			updateRestart: "Redémarrer…",
			updateRestartConfirm: "Redémarrer Home Assistant maintenant\xA0? Il sera indisponible pendant le redémarrage.",
			updateRestartNow: "Redémarrer",
			updateCancel: "Annuler",
			updateRestartFailed: "Home Assistant n’a pas redémarré\xA0: {error}"
		},
		haInstall: {
			title: "Installer Panel Assistant sur un panneau",
			introduction: "Branchez le panneau à cet ordinateur avec un câble USB. Une nouvelle fenêtre le trouvera et installera l’application.",
			release: "Version",
			loading: "Chargement des versions…",
			catalogError: "Impossible de charger la liste des versions.",
			empty: "Aucune version n’est encore disponible. Réessayez plus tard.",
			choose: "Version recommandée",
			otherVersions: "Choisir une autre version",
			testing: "version de test",
			devBuild: "dev",
			retry: "Réessayer",
			start: "Continuer",
			cancel: "Annuler",
			ready: "",
			unavailable: "Le programme d’installation n’est pas disponible. Mettez à jour Panel Assistant, puis réessayez.",
			admin: "Demandez à un administrateur Home Assistant d’installer les panneaux.",
			waiting: "Continuez dans la nouvelle fenêtre.",
			preparing: "Préparation de l’application…",
			downloading: "Préparation de l’application…",
			verifying: "Préparation de l’application…",
			verified: "Continuez dans la nouvelle fenêtre.",
			installed: "Panel Assistant est installé. Terminez la configuration du panneau dans la fenêtre que vous avez ouverte pour l’installation, puis fermez cet onglet.",
			cancelled: "Annulé.",
			popup_blocked: "Votre navigateur a bloqué la nouvelle fenêtre. Autorisez les fenêtres contextuelles pour cette page, puis appuyez sur « Continuer ».",
			invalid_request: "Choisissez d’abord une version.",
			failed: "Cela n’a pas fonctionné. Appuyez sur « Continuer » pour réessayer."
		},
		installer: {
			title: "Configurer votre panneau",
			preparing: "Préparation de l’application…",
			preparingSlow: "La préparation de l’application se poursuit. Gardez l’onglet Home Assistant ouvert.",
			connectHeading: "Connecter votre panneau",
			connectBody: "Branchez le panneau à cet ordinateur avec un câble USB, puis appuyez sur « Trouver mon panneau ».",
			usbDebugging: "Le débogage USB doit être activé dans les paramètres pour les développeurs du panneau.",
			usbDebuggingHelp: "Comment l’activer",
			connect: "Trouver mon panneau",
			allowHeading: "Autoriser cet ordinateur",
			allowBody: "Sur le panneau, cochez « Toujours autoriser cet ordinateur » et appuyez sur « Autoriser », pour que Panel Assistant puisse le mettre à jour plus tard sans le câble.",
			checkingPanel: "Vérification de votre panneau…",
			confirmHeading: "Prêt à installer",
			confirmBody: "L’application sera installée et deviendra l’écran d’accueil de votre panneau. Panel Assistant ne supprime ni ne désactive vos autres applications.",
			install: "Installer",
			restartedDifferentVersion: "Une tentative d’installation précédente utilisait une autre version. Cette tentative a été mise de côté.",
			alreadyInstalledHeading: "Déjà installée",
			alreadyInstalledBody: "Cette version est déjà sur votre panneau. Continuez pour terminer sa configuration ; rien ne sera copié ni réinstallé.",
			continueSetup: "Continuer",
			progressHeading: "Installation en cours",
			stepCopying: "Copie de l’application sur votre panneau…",
			stepFinishingCopy: "Fin de la copie…",
			stepInstalling: "Installation…",
			stepStarting: "Démarrage de l’application…",
			stepPermissions: "L’application reçoit ce qu’il lui faut pour fonctionner…",
			stepOpening: "Ouverture de la configuration de votre panneau…",
			stepWebView: "Mise à jour du moteur du navigateur du panneau…",
			stepWebViewUpdated: "Le moteur du navigateur du panneau est à jour.",
			stepWebViewKept: "Le moteur du navigateur du panneau a été laissé en l’état.",
			keepConnected: "Gardez le câble branché jusqu’à la fin.",
			doneHeading: "Installée",
			doneOpening: "Ouverture de la configuration de votre panneau…",
			doneManual: "Terminez la configuration sur l’écran du panneau.",
			openSetup: "Ouvrir la configuration du panneau",
			errorHeading: "Cela n’a pas fonctionné",
			tryAgain: "Réessayer",
			backToHa: "Retour à Home Assistant",
			details: "Détails pour l’assistance",
			unsupported: "Ce navigateur ne peut pas communiquer avec les appareils USB. Ouvrez cette page dans Chrome ou Edge sur un ordinateur.",
			handoffFailure: "Impossible de récupérer l’application depuis Home Assistant. Retournez dans Home Assistant et recommencez.",
			noSelection: "Aucun panneau n’a été choisi. Appuyez sur « Trouver mon panneau » et sélectionnez-le dans la liste, ou essayez un autre câble : certains alimentent le panneau sans transmettre de données.",
			connectionTimeout: "Le panneau n’a pas répondu. Vérifiez que le câble est bien branché, ou changez-le : un câble peut alimenter le panneau sans transmettre de données.",
			disconnected: "Le panneau a été déconnecté. Rebranchez-le, attendez qu’il démarre, puis appuyez sur « Réessayer ».",
			cancelled: "Annulé.",
			pageClosed: "La page a été fermée.",
			progress: "Progression",
			installProgress: "Progression de l’installation",
			licenses: "Licences tierces",
			doneAnotherHomeAssistant: "Ce panneau a une session ouverte sur un autre Home Assistant. Changez de Home Assistant et connectez-vous sur le panneau pour le connecter ici.",
			reconnectedHeading: "Panel Assistant peut de nouveau joindre ce panneau",
			reconnectedBody: "Ce panneau a déjà l'application, rien n'a donc été installé. Home Assistant peut maintenant mettre à jour l'application via votre réseau."
		},
		errors: {
			installErrorGeneric: "Une erreur s’est produite. Gardez le panneau branché et appuyez sur « Réessayer ».",
			installErrorUsbBusy: "Une autre application utilise la connexion USB. Fermez les autres applications qui utilisent la connexion USB du panneau, puis appuyez sur « Réessayer ».",
			installErrorBusy: "Le panneau est occupé par une autre installation. Attendez une minute, puis réessayez.",
			installErrorStorage: "Ce navigateur n’a pas pu enregistrer sa progression. Autorisez ce site à stocker des données, puis réessayez.",
			installErrorTarget: "Un autre panneau a été connecté. Branchez le même panneau et réessayez.",
			installErrorArtifact: "Le téléchargement de l’application n’a pas pu être vérifié. Retournez dans Home Assistant et recommencez.",
			installErrorNotClean: "L’application est déjà sur ce panneau. Mettez-la plutôt à jour depuis Home Assistant.",
			installErrorIncompatible: "Ce panneau ne peut pas exécuter cette version de l’application.",
			installErrorConnection: "La connexion au panneau a été interrompue. Gardez-le branché et appuyez sur « Réessayer ».",
			installErrorHealth: "L’application est installée mais n’a pas encore démarré. Patientez un moment, puis réessayez.",
			installErrorPermissions: "L’application est installée, mais ses autorisations n’ont pas pu être confirmées. Vous pouvez réessayer sans risque : gardez le panneau branché et appuyez sur « Réessayer »."
		},
		journey: {
			version: "Version",
			connect: "Connecter",
			install: "Installer",
			setup: "Configurer"
		},
		sidebarReason: {
			update: "mise à jour",
			settings: "paramètres",
			recovery: "récupération",
			reboot: "redémarrage du système"
		},
		support: {
			stopped: "Arrêté",
			cause: "Cause",
			failedCheck: "Vérification échouée",
			error: "Erreur",
			release: "Version",
			panel: "Panneau",
			copied: "Copié",
			savedProgress: "Progression enregistrée",
			earlierCopy: "Copie précédente",
			stagedCopy: "Copie préparée",
			setAside: "Mis de côté",
			alreadyInstalled: "Déjà installée",
			permissions: "Autorisations",
			setupAddress: "Adresse de configuration",
			setupHandover: "Passage à la configuration",
			displaySizing: "Taille d’affichage et du texte",
			networkAdb: "ADB réseau",
			copiedDetail: "{bytes} octets envoyés ; en attente de confirmation du panneau",
			none: "aucun",
			setupMissing: "introuvable ; la configuration continue sur le panneau",
			webview: "WebView"
		},
		allPanels: {
			menu: "Menu",
			allPanels: "Tous les panneaux",
			panelsGroup: "Panneaux",
			tabOverview: "Vue d’ensemble",
			tabSettings: "Paramètres",
			tabLogs: "Journaux",
			logsCard: "Journaux des panneaux",
			logsCardHelp: "Une destination et un niveau de journalisation communs à tous les panneaux, y compris ceux ajoutés par la suite. Quand la destination est réglée sur « Désactivé », l’onglet Journaux affiche les nouvelles lignes en direct uniquement tant qu’il est ouvert.",
			logsHelp: "À propos des journaux des panneaux",
			close: "Fermer",
			descDestination: "Destination des journaux de chaque panneau.",
			descHost: "Nom ou adresse du serveur Syslog, ou URL HTTP complète.",
			descPort: "Port Syslog sur ce serveur.",
			descAlso: "Conserver aussi une copie dans Home Assistant.",
			descAppLevel: "Niveau minimal de gravité des messages de l’application envoyés.",
			descSystemLevel: "Niveau minimal de gravité des messages Android envoyés.",
			destination: "Destination",
			destinationOff: "Désactivé",
			destinationHomeAssistant: "Journal de Home Assistant",
			destinationUdp: "Syslog (UDP)",
			destinationTcp: "Syslog (TCP)",
			destinationHttp: "HTTP",
			destinationSaved: "{endpoint} ({protocol}), enregistré sur {panel}",
			host: "Hôte ou URL HTTP",
			port: "Port",
			alsoHomeAssistant: "Écrire aussi dans le journal de Home Assistant",
			appLevel: "Niveau de journalisation de l’application",
			systemLevel: "Niveau de journalisation du système",
			levelOff: "Désactivé",
			levelVerbose: "Détaillé",
			levelDebug: "Débogage",
			levelInfo: "Information",
			levelWarning: "Avertissement",
			levelError: "Erreur",
			levelFatal: "Fatal",
			saving: "Enregistrement…",
			saved: "Enregistré. Les panneaux qui envoient des journaux se reconnectent pour appliquer le nouveau paramètre.",
			errorHost: "Saisissez un hôte ou une URL HTTP.",
			errorSaved: "Cette destination enregistrée n’est plus disponible. Choisissez-en une autre.",
			errorInvalid: "Vérifiez l’hôte, l’URL et le port.",
			errorFailed: "Panel Assistant n’a pas enregistré le paramètre. Réessayez.",
			filterPanel: "Panneau",
			filterSource: "Source",
			filterPriority: "Niveau minimum",
			sourceAll: "Toutes les sources",
			sourceApp: "Application",
			sourceSystem: "Système",
			sourceConsole: "Console du navigateur",
			logsOff: "Quand la destination des journaux est réglée sur « Désactivé », cet onglet affiche les nouvelles lignes en direct uniquement tant qu’il est ouvert. Choisissez une destination dans les Paramètres pour les conserver.",
			logsNotConnected: "{panel} n’est pas connecté et n’envoie donc aucun journal pour le moment.",
			logsNotOffered: "{panel} exécute une application qui n’envoie pas ses journaux à Panel Assistant.",
			openSettings: "Modifier dans les Paramètres",
			logsHint: "Lignes reçues par Panel Assistant de chaque panneau depuis le démarrage de Home Assistant, les plus récentes en premier, jusqu’à 500 par panneau. Elles ne sont pas enregistrées.",
			logsEmpty: "Aucune ligne de journal pour le moment. Les nouvelles lignes apparaissent ici à mesure que les panneaux les envoient.",
			tabEntities: "Filtre d’entités",
			tabProfiles: "Profils",
			tabBackups: "Sauvegardes",
			pause: "Mettre en pause",
			resume: "Reprendre",
			clear: "Effacer",
			follow: "Suivre les nouvelles lignes",
			filterText: "Filtrer les lignes",
			searchCard: "Panneaux connus des autres applications",
			searchLabel: "Les rechercher après le démarrage de Home Assistant",
			descSearch: "Une seule fois, 15 minutes après le démarrage de Home Assistant et uniquement pendant son inactivité, Panel Assistant examine les appareils connus de Fully Kiosk, Shelly, ESPHome et de l’application Home Assistant Companion, puis propose les panneaux qu’il y trouve dans Découverts. Les adresses déjà ajoutées ne sont pas contactées. L’ouverture d’Ajouter une intégration lance toujours cette recherche.",
			searchSaved: "Enregistré.",
			descriptions: "Descriptions",
			gesturesCard: "Gestes",
			gestureAbout: "À propos de {gesture}",
			gestureNothing: "Aucune action",
			gestureAdd: "Ajouter un geste",
			gestureAddDesc: "Edges, two fingers, held corners and the wave. One-finger swipes and taps stay with the dashboard's cards. Fixed on every panel: bottom edge swipe up (navigation bar), seven taps top-left (unlock) and touch to wake.",
			gestureChoose: "Choisir…",
			gestureRunsInHa: "S’exécute dans Home Assistant avec le nom et la pièce de ce panneau.",
			gestureHelpHa: "Les scripts, les automatisations, les actions de pièce et l’événement de geste s’exécutent dans Home Assistant avec le nom du panneau, sa pièce et le geste. Un même choix fonctionne ainsi dans chaque pièce.",
			gestureDiffers: "Différent",
			gestureDiffersLine: "{panel} : {action}.",
			gestureReset: "Réinitialiser",
			gestureResetLabel: "Rétablir pour {gesture} sur {panel} la valeur définie dans « Tous les panneaux »",
			gestureSaved: "Enregistré. Les panneaux connectés appliquent le réglage immédiatement, les autres à leur prochaine connexion.",
			gestureResetDone: "Réinitialisé. Ce panneau suit de nouveau le réglage de « Tous les panneaux ».",
			gestureErrorPanel: "Ce panneau est déconnecté. Son réglage ne peut pas être réinitialisé pour le moment.",
			gestureErrorRefused: "Le panneau n’a pas réinitialisé son réglage. Réessayez.",
			gestureTriggerEdgeTop: "Glissement vers le bas depuis le bord supérieur",
			gestureDescEdgeTop: "Commencez à 24 dp ou moins du bord supérieur et glissez vers le bas.",
			gestureTriggerEdgeLeft: "Glissement vers l’intérieur depuis le bord gauche",
			gestureDescEdgeLeft: "Faites glisser un doigt depuis le bord gauche.",
			gestureTriggerEdgeRight: "Glissement vers l’intérieur depuis le bord droit",
			gestureDescEdgeRight: "Faites glisser un doigt depuis le bord droit.",
			gestureTriggerTwoLeft: "Glissement à deux doigts vers la gauche",
			gestureDescTwoLeft: "N’importe où sur le tableau de bord.",
			gestureTriggerTwoRight: "Glissement à deux doigts vers la droite",
			gestureDescTwoRight: "N’importe où sur le tableau de bord.",
			gestureTriggerTwoUp: "Glissement à deux doigts vers le haut",
			gestureDescTwoUp: "N’importe où sur le tableau de bord.",
			gestureTriggerTwoDown: "Glissement à deux doigts vers le bas",
			gestureDescTwoDown: "N’importe où sur le tableau de bord.",
			gestureTriggerTwoDoubleTap: "Double appui à deux doigts",
			gestureDescTwoDoubleTap: "N’importe où sur le tableau de bord.",
			gestureTriggerHoldTopLeft: "Appui long dans le coin supérieur gauche",
			gestureDescHoldTopLeft: "Environ une seconde. Sept appuis rapides à cet endroit permettent toujours de déverrouiller le tableau de bord.",
			gestureTriggerHoldTopRight: "Appui long dans le coin supérieur droit",
			gestureDescHoldTopRight: "Environ une seconde.",
			gestureTriggerHoldBottomLeft: "Appui long dans le coin inférieur gauche",
			gestureDescHoldBottomLeft: "Environ une seconde.",
			gestureTriggerHoldBottomRight: "Appui long dans le coin inférieur droit",
			gestureDescHoldBottomRight: "Environ une seconde.",
			gestureTriggerWave: "Passage de la main, écran éteint",
			gestureDescWave: "Passez la main devant le panneau lorsque l’écran est éteint. Uniquement sur les panneaux équipés d’un capteur de proximité.",
			gestureGroupNavigation: "Navigation",
			gestureGroupDashboards: "Tableaux de bord",
			gestureGroupScreen: "Écran",
			gestureGroupPanel: "Panneau",
			gestureGroupCameras: "Caméras",
			gestureGroupAssist: "Assist",
			gestureGroupScripts: "Scripts",
			gestureGroupAutomations: "Automatisations",
			gestureGroupArea: "Pièce de ce panneau",
			gestureGroupHomeAssistant: "Home Assistant",
			gestureGroupMedia: "Médias",
			gestureTargetDashboards: "Ouvrir {name}",
			gestureTargetCameras: "Afficher {name}",
			gestureTargetScripts: "Exécuter {name}",
			gestureTargetAutomations: "Déclencher {name}",
			gestureActionBack: "Retour",
			gestureActionNextView: "Vue suivante",
			gestureActionPreviousView: "Vue précédente",
			gestureActionDefaultDashboard: "Tableau de bord par défaut",
			gestureActionReload: "Recharger la page",
			gestureActionSearch: "Recherche rapide",
			gestureActionWake: "Rallumer l’écran",
			gestureActionScreenOff: "Éteindre l’écran",
			gestureActionScreensaver: "Démarrer ou arrêter l’écran de veille",
			gestureActionBrightnessUp: "Augmenter la luminosité",
			gestureActionBrightnessDown: "Réduire la luminosité",
			gestureActionNavbar: "Afficher la barre de navigation",
			gestureActionSettings: "Ouvrir les paramètres du panneau",
			gestureActionLauncher: "Lanceur d’applications",
			gestureActionLock: "Verrouiller ou déverrouiller le tableau de bord",
			gestureActionGuide: "Afficher le guide des gestes",
			gestureActionAssist: "Démarrer Assist",
			gestureActionAssistStop: "Arrêter Assist",
			gestureActionAreaLightsOff: "Éteindre les lumières de cette pièce",
			gestureActionAreaLightsOn: "Allumer les lumières de cette pièce",
			gestureActionEvent: "Envoyer un événement de geste",
			gestureActionPlayPause: "Lire ou mettre en pause le média de ce panneau"
		},
		entityFilter: /* @__PURE__ */ JSON.parse("{\"liveUnavailable\":\"Les mises à jour en direct sont indisponibles. Les données affichées peuvent être obsolètes. Rechargez pour vous reconnecter.\",\"prototype\":\"Development\",\"notice\":\"v1.1 development. Each manual choice is stored in the authoritative dashboard document immediately. Stored choices do not change panel entity filters. Earlier preview choices are not imported.\",\"about\":\"À propos des choix enregistrés\",\"details\":\"Détails du tableau de bord\",\"title\":\"Filtre d’entités côté serveur\",\"dashboard\":\"Tableau de bord\",\"findings\":\"Constats\",\"findingsHelp\":\"« Marquer comme examiné » enregistre l’examen de ce type de constat pour cette vue. « Approuver » enregistre la liste finie des entités correspondant au sélecteur dans les données du tableau de bord. « Réinitialiser » efface l’enregistrement de l’examen et l’approbation de ce sélecteur. Les filtres d’entités des panneaux restent inchangés.\",\"noFindings\":\"Cette analyse n’a produit aucun constat. Cela ne prouve pas que toutes les entités qu’un tableau de bord pourrait consulter sont couvertes.\",\"entities\":\"Entités\",\"search\":\"Rechercher sur cette page\",\"entityId\":\"Identifiant d’entité\",\"addPin\":\"Épingler une entité\",\"entitiesHelp\":\"Chaque changement de mode est enregistré immédiatement. «\xA0Automatique\xA0» retire une inclusion ou une exclusion manuelle. «\xA0Épinglée\xA0» enregistre une inclusion et «\xA0Exclue\xA0» enregistre une exclusion. Cochez plusieurs entités pour les modifier en une seule opération. La sélection est conservée d’une page à l’autre. Vous pouvez épingler un identifiant d’entité connu de Home Assistant, même si cette entité n’a pas d’état actuel. La recherche filtre uniquement cette page.\",\"noEntities\":\"Aucune entité correspondante.\",\"previous\":\"Précédent\",\"next\":\"Suivant\",\"automatic\":\"Automatique\",\"pinned\":\"Épinglée\",\"excluded\":\"Exclue\",\"invalidEntity\":\"Saisissez un identifiant d’entité en minuscules, par exemple light.kitchen, de 255 caractères au maximum.\",\"conflict\":\"Les choix enregistrés ont changé ailleurs. Rechargez le tableau de bord avant de choisir à nouveau une action.\",\"unknownDashboard\":\"Ce tableau de bord n’est plus disponible. Rechargez la liste des tableaux de bord.\",\"confirmationRequired\":\"L’exclusion exige une analyse à jour du tableau de bord. Si celui-ci référence l’entité, une confirmation à jour de son exclusion est aussi nécessaire. Rechargez les données avant de réessayer.\",\"unavailable\":\"L’analyse actuelle du tableau de bord est indisponible. Les exclusions et les approbations de sélecteurs ne peuvent pas être enregistrées. Rechargez les données pour actualiser les informations disponibles.\",\"invalidEdit\":\"Panel Assistant a refusé d’enregistrer ce choix. Vérifiez-le et réessayez.\",\"failed\":\"Panel Assistant n’a pas pu mener cette demande à bien. Rechargez les données avant de réessayer.\",\"excludeConfirm\":\"Le tableau de bord enregistré fait référence à {entity}. Enregistrer une exclusion pour cette entité ? Les filtres d’entités des panneaux restent inchangés.\",\"loading\":\"Chargement des données enregistrées du tableau de bord…\",\"noDashboards\":\"Aucun tableau de bord disponible.\",\"saving\":\"Enregistrement du choix…\",\"saved\":\"Choix manuel enregistré. Les filtres d’entités des panneaux restent inchangés.\",\"configReference\":\"Référence dans le tableau de bord\",\"candidate\":\"Entité candidate\",\"manual\":\"Choix manuel enregistré\",\"modeFor\":\"Mode de {entity}\",\"page\":\"{first}–{last} sur {total}\",\"summary\":\"Références dans le tableau de bord : {static} · candidates : {candidates} · épinglages enregistrés : {pins} · exclusions enregistrées : {exclusions}\",\"analyzedAt\":\"Analyse : {time} · révision {revision}\",\"notAnalyzed\":\"Ce tableau de bord n’a pas encore été analysé.\",\"findingSource\":\"Vue : {view} · {source}\",\"findingSize\":\"Taille : {size}\",\"findingLimit\":\"Taille : {size} · limite : {limit}\",\"reload\":\"Recharger\",\"snapshotChanged\":\"Les données du tableau de bord ont changé pendant la navigation entre les pages. Rechargez-les avant de continuer.\",\"staleIncarnation\":\"Ce tableau de bord a été remplacé. Rechargez les données avant de choisir à nouveau une action.\",\"unknownEntity\":\"Home Assistant ne connaît pas cet identifiant d’entité. Les modes « Épinglée » et « Exclue » exigent un état actuel de l’entité ou une entrée dans le registre des entités.\",\"storageError\":\"Panel Assistant n’a pas pu confirmer l’enregistrement. Rechargez les données pour vérifier les choix enregistrés.\",\"unauthorized\":\"Un accès administrateur est nécessaire. Rechargez les données après avoir récupéré l’accès.\",\"observed\":\"Observée\",\"refreshed\":\"Les données enregistrées du tableau de bord ont été rechargées. Les filtres d’entités des panneaux restent inchangés.\",\"findingAcknowledge\":\"Marquer comme examiné\",\"findingAccept\":\"Approuver\",\"findingRestore\":\"Réinitialiser\",\"findingAcknowledged\":\"Examiné\",\"findingAccepted\":\"Approuvé\",\"findingStale\":\"Approbation obsolète\",\"findingAbsent\":\"N’est plus présent\",\"findingPending\":\"Aucune décision enregistrée\",\"findingAcceptConfirm\":\"Enregistrer l’approbation des entités correspondant à ce sélecteur ({size} au total, {source}) ? Cette action modifie les données enregistrées du tableau de bord. Les filtres d’entités des panneaux restent inchangés.\",\"findingSaved\":\"Décision relative au constat enregistrée. Les filtres d’entités des panneaux restent inchangés.\",\"findingChanged\":\"Ce constat a changé ou n’est plus disponible. Rechargez les données avant de choisir à nouveau une action.\",\"findingNotAcceptable\":\"Ce constat ne peut pas être approuvé. Rechargez les données pour consulter l’analyse actuelle.\",\"findingConfirmationRequired\":\"L’approbation exige une analyse à jour du tableau de bord et une confirmation correspondant à cette analyse. Rechargez les données avant de réessayer.\",\"retiredTitle\":\"Tableaux de bord archivés\",\"retiredLoad\":\"Charger le catalogue des documents archivés\",\"retiredHelp\":\"Consultez les anciens épinglages d’entités. Si vous les reprenez, ils sont ajoutés au document actuel du même tableau de bord. Les exclusions actuelles restent prioritaires. Les exclusions archivées et les décisions relatives aux constats ne sont pas copiées. Les filtres d’entités des panneaux restent inchangés.\",\"retiredEmpty\":\"Aucun document archivé.\",\"retiredInspect\":\"Consulter les épinglages\",\"retiredAt\":\"Archivé : {time} · instance {incarnation}\",\"retiredCounts\":\"Épinglages archivés : {pins} · exclusions archivées : {exclusions}\",\"retiredNoPins\":\"Ce document archivé ne contient aucun épinglage d’entité.\",\"retiredAdopt\":\"Reprendre les épinglages archivés\",\"retiredTargetRequired\":\"Sélectionnez le document actuel de ce tableau de bord pour reprendre ses épinglages archivés.\",\"retiredConfirm\":\"Reprendre tous les épinglages archivés de {dashboard} (instance {incarnation}) dans son document actuel ({pins} au total) ? Les exclusions actuelles restent prioritaires. Les exclusions archivées et les décisions relatives aux constats ne sont pas copiées. Les filtres d’entités des panneaux restent inchangés.\",\"retiredSaved\":\"Épinglages enregistrés : {added} · entités déjà épinglées : {already} · entités ignorées en raison d’une exclusion actuelle : {skipped}. Les filtres d’entités des panneaux restent inchangés.\",\"retiredNotFound\":\"Ce document archivé n’est plus disponible. Rechargez les documents archivés.\",\"retirementPending\":\"L’archivage n’est pas terminé. Les épinglages ne peuvent pas encore être repris. Rechargez les données une fois l’archivage terminé.\",\"retiredInvalid\":\"Ce document archivé n’a pas pu être validé. Ses épinglages ne peuvent pas être repris.\",\"retiredAttribution\":\"Ancien choix « {mode} » · {actor} · {time}\",\"activateExclusion\":\"Activer l’exclusion\",\"inactiveLabel\":\"Exclusion inactive · {reason} · {time}\",\"inactiveUnknown\":\"Exclusion inactive · détails indisponibles\",\"inactivePanelConflict\":\"Conflit avec un panneau\",\"inactivePreviouslyServed\":\"Ce panneau a déjà été pris en charge par le serveur\",\"inactiveUnverifiedImport\":\"Exclusion importée à vérifier\",\"inactiveConfirm\":\"Activer l’exclusion inactive de {entity} dans {dashboard} ? Motif historique : {reason} · {time}. {impact} L’activation supprime tout épinglage actuel de cette entité. Une exclusion active sera enregistrée. Les filtres d’entités des panneaux restent inchangés.\",\"inactiveStaticImpact\":\"La configuration actuelle du tableau de bord fait référence à cette entité. L’activation exclut cette référence des données enregistrées du tableau de bord.\",\"inactiveSaved\":\"Exclusion activée et enregistrée. Les filtres d’entités des panneaux restent inchangés.\",\"inactiveChanged\":\"Cette exclusion inactive a changé ou n’est plus disponible. Rechargez les données avant de l’activer.\",\"inactiveConfirmationRequired\":\"L’activation exige le choix d’exclusion inactive actuel et une confirmation pour le tableau de bord. Rechargez les données avant de réessayer.\",\"inactiveCount\":\"Exclusions inactives : {count}\",\"retiredRemove\":\"Supprimer l’enregistrement archivé\",\"retiredRemoveHelp\":\"Supprime définitivement cet enregistrement archivé. Le tableau de bord actuel et les filtres d’entités des panneaux restent inchangés.\",\"retiredRemoveConfirm\":\"Supprimer définitivement l’enregistrement archivé de {dashboard} (instance {incarnation}) ? Les données de cet enregistrement sur les entités épinglées, les exclusions et les décisions relatives aux constats seront supprimées. Cette action est irréversible. Le tableau de bord actuel et les filtres d’entités des panneaux restent inchangés.\",\"retiredRemoved\":\"Enregistrement archivé supprimé.\",\"retiredRemovalMarker\":\"Suppression en attente · {actor} · {time}\",\"retiredRemoveRetry\":\"Réessayer la suppression\",\"retiredRemovalPending\":\"La suppression de cet enregistrement archivé est en attente. Rechargez la vue, chargez le catalogue, puis sélectionnez « Réessayer la suppression ». Pour le moment, il est impossible de consulter l’enregistrement ou de reprendre ses entités épinglées.\",\"statusUnavailable\":\"Indisponible\",\"documentTitle\":\"Titre du tableau de bord : {title}\",\"documentKey\":\"Clé du tableau de bord : {key}\",\"registrationStatus\":\"Inscription : {status}\",\"registrationRegistered\":\"Inscrit\",\"registrationMissing\":\"Absent\",\"registrationReplaced\":\"Remplacé\",\"observedCount\":\"Observations conservées : {count}\",\"clearObserved\":\"Effacer les observations issues de l’apprentissage\",\"clearObservedConfirm\":\"Effacer toutes les observations issues de l’apprentissage pour {dashboard} ({count} au total) ? Les données de diagnostic brutes et les choix manuels sont conservés. Cette action est irréversible. Les filtres d’entités des panneaux restent inchangés.\",\"observedCleared\":\"Les observations issues de l’apprentissage ont été effacées. Les données de diagnostic brutes et les choix manuels ont été conservés. Les filtres d’entités des panneaux restent inchangés.\",\"reportDay\":\"Jour de rapport {day}\",\"lastChange\":\"Dernière modification de l’ensemble d’entités du document : {time} · ajouts : {added} · retraits : {removed} · {reasons}\",\"discoveryTitle\":\"Comment les entités sont trouvées\",\"discoveryHelp\":\"Panel Assistant trouve à trois endroits les entités utilisées par ce tableau de bord. Chaque ligne indique quand quelque chose a été trouvé pour la dernière fois à l’endroit correspondant.\",\"discoveryServer\":\"Configuration du tableau de bord · Dernière lecture le {time}. Entités trouvées : {count}. La configuration est lue à l’enregistrement du tableau de bord et au moins une fois par heure.\",\"discoveryServerNever\":\"Configuration du tableau de bord · Pas encore lue.\",\"discoveryPanel\":\"Rapports des panneaux · Entités signalées : {count}. Dernier rapport le {time}. Entités ajoutées automatiquement au filtre parce qu’un panneau en avait besoin : {added}. Entités hors du filtre : {outside}.\",\"discoveryPanelNone\":\"Rapports des panneaux · Aucun panneau n’a envoyé de rapport pour ce tableau de bord au cours des 30 derniers jours.\",\"discoveryBrowser\":\"Éditeur de tableaux de bord et navigateurs · Entités observées : {count}. Dernière observation le {time}. Parmi elles, entités hors du filtre : {outside}.\",\"discoveryBrowserNone\":\"Éditeur de tableaux de bord et navigateurs · Aucune surveillance. Panel Assistant n’ajoute aucun script aux pages de Home Assistant et ne détecte donc aucune entité pendant la modification d’un tableau de bord. L’enregistrement du tableau de bord déclenche la lecture de la configuration décrite ci-dessus.\",\"lastChangeUnavailable\":\"Dernière modification de l’ensemble d’entités du document : {status}\",\"coverageStatus\":\"Couverture : {status}\",\"coverageUnqualified\":\"Non confirmée\",\"panelConvergence\":\"Convergence sur les panneaux : {status}\",\"bulkPin\":\"Épingler la sélection\",\"bulkAutomatic\":\"Passer la sélection en mode automatique\",\"bulkExclude\":\"Exclure la sélection\",\"bulkSelectFirst\":\"Sélectionnez d’abord au moins une entité.\",\"bulkInactive\":\"Entités sélectionnées avec une exclusion à activer\xA0: {count}. Activez chaque exclusion sur la ligne correspondante ou décochez l’entité.\",\"bulkExcludeConfirmOne\":\"Enregistrer une exclusion pour {count} entité sélectionnée\xA0? Les filtres d’entités des panneaux restent inchangés.\",\"bulkExcludeConfirmOther\":\"Enregistrer des exclusions pour {count} entités sélectionnées\xA0? Les filtres d’entités des panneaux restent inchangés.\",\"bulkExcludeReferenced\":\"Le tableau de bord enregistré fait référence à {count} d’entre elles.\",\"bulkSaved\":\"{changed} choix manuels sur {requested} ont été modifiés et enregistrés en une seule opération. Les filtres d’entités des panneaux restent inchangés.\",\"bulkSavedSkippedOne\":\"{changed} choix manuels sur {requested} ont été modifiés et enregistrés en une seule opération. 1 ligne est restée telle quelle, car Home Assistant ne connaît aucune entité portant ce nom. Les filtres d’entités des panneaux restent inchangés.\",\"bulkSavedSkippedOther\":\"{changed} choix manuels sur {requested} ont été modifiés et enregistrés en une seule opération. {skipped} lignes sont restées telles quelles, car Home Assistant ne connaît aucune entité portant ces noms. Les filtres d’entités des panneaux restent inchangés.\",\"selectedNone\":\"Aucune entité sélectionnée\",\"selectedOne\":\"{count} entité sélectionnée\",\"selectedOther\":\"{count} entités sélectionnées\",\"selectPage\":\"Sélectionner toutes les entités affichées\",\"selectEntity\":\"Sélectionner {entity}\",\"columnEntity\":\"Entité\",\"columnChanges\":\"Changements\",\"columnBytes\":\"Données\",\"columnPeriod\":\"Dernière heure / dernières 24 h\",\"columnReason\":\"Motif\",\"columnLastRead\":\"Dernière lecture\",\"columnMode\":\"Mode\",\"notRecorded\":\"Non enregistré\",\"volumeNote\":\"Les colonnes «\xA0Changements\xA0» et «\xA0Données\xA0» s’appuient sur l’enregistreur de Home Assistant. Elles indiquent les changements d’état de l’entité enregistrés au cours de la dernière heure et des dernières 24 heures, ainsi que la taille de l’état et des attributs contenus dans ces changements. Ces chiffres donnent une estimation de ce que reçoit un panneau abonné à l’entité. Le vert, l’orange et le rouge distinguent les tiers inférieur, moyen et supérieur des entités de ce tableau de bord. Rechargez pour consulter des chiffres plus récents. Home Assistant les calcule au plus une fois toutes les cinq minutes.\",\"volumeUnavailable\":\"Les valeurs «\xA0Changements\xA0» et «\xA0Données\xA0» ne sont pas affichées, car l’enregistreur de Home Assistant est à l’arrêt.\",\"lastReadReportDay\":\"Dernière lecture : {day}\"}"),
		profiles: /* @__PURE__ */ JSON.parse("{\"title\":\"Profils matériels\",\"note\":\"Les profils partagés mettent automatiquement à jour les panneaux affectés lors de leur enregistrement. Les panneaux hors ligne sont mis à jour à leur reconnexion. Les profils fournis restent inchangés ; modifiez une copie pour les personnaliser. Pour rétablir un panneau, utilisez la section « Migration et récupération » ci-dessous.\",\"about\":\"À propos des profils matériels\",\"library\":\"Profils et historique des révisions\",\"librarySize\":\"YAML stocké : {size}\",\"delete\":\"Supprimer la révision\",\"deleteConfirm\":\"Supprimer définitivement cette révision de « {profile} » de la bibliothèque de Home Assistant ? Les copies présentes sur les panneaux sont conservées. Un panneau pourrait encore avoir besoin de la copie de la bibliothèque pour sa récupération.\",\"deleted\":\"Révision supprimée de la bibliothèque.\",\"new\":\"Nouveau profil\",\"fork\":\"Modifier une copie\",\"discard\":\"Abandonner les modifications\",\"yaml\":\"YAML du profil (collez du YAML pour importer)\",\"save\":\"Enregistrer le profil\",\"target\":\"Panneau cible\",\"inspect\":\"Actualiser l’état du panneau\",\"preview\":\"Valider pour le panneau\",\"deliver\":\"Envoyer au panneau\",\"panelProfiles\":\"Profils sur ce panneau\",\"capture\":\"Copier la révision du panneau dans la bibliothèque\",\"activate\":\"Activer la révision de la bibliothèque (redémarrer l’application)\",\"chooseProfile\":\"Choisir un profil ou une révision\",\"choosePanel\":\"Choisissez un panneau\",\"stock\":\"Fourni\",\"custom\":\"Personnalisé\",\"offline\":\"hors ligne\",\"stockHelp\":\"Les révisions fournies restent inchangées. Leur modification enregistre une révision personnalisée.\",\"customHelp\":\"Modifier la dernière révision met à jour tous les panneaux qui la suivent. L’enregistrement conserve les révisions précédentes dont un panneau peut avoir besoin.\",\"unsaved\":\"Modifications non enregistrées. Le bouton « Vérifier » les teste sans les enregistrer. L’enregistrement d’un profil partagé met à jour les panneaux qui l’utilisent.\",\"keepDraft\":\"Enregistrez ou abandonnez vos modifications avant de choisir un autre profil.\",\"forkHelp\":\"Modifiez et enregistrez un profil personnalisé indépendant. Les panneaux suivant l’original conservent leur profil actuel.\",\"failed\":\"L’opération a échoué. Actualisez et réessayez.\",\"working\":\"En cours…\",\"saved\":\"Profil enregistré dans la bibliothèque.\",\"refreshed\":\"État du panneau actualisé.\",\"validated\":\"Le résultat de la validation a été reçu. Examinez les détails avant l’envoi.\",\"delivered\":\"Révision envoyée. Le profil actuel du panneau a été conservé.\",\"activationRequested\":\"Activation demandée. Actualisez l’état après le redémarrage de l’application pour vérifier la révision active.\",\"refused\":\"Le panneau n’a pas terminé cette opération. Examinez les détails.\",\"activationState\":\"État d’activation\",\"active\":\"Profil actif\",\"reportedProfile\":\"Profil signalé\",\"reload\":\"Recharger la bibliothèque et les affectations\",\"profileType\":\"Type de panneau fourni\",\"chooseType\":\"Quel type de panneau ?\",\"assignType\":\"Utiliser le profil comme valeur partagée par défaut du type\",\"clearType\":\"Effacer la valeur par défaut commune au type\",\"assignPanel\":\"Utiliser le profil pour ce panneau\",\"clearPanel\":\"Effacer l’exception du panneau\",\"storedAssignments\":\"Affectations enregistrées (l’exception du panneau est prioritaire)\",\"desired\":\"Profil souhaité\",\"assignmentSaved\":\"Affectation enregistrée. Les panneaux affectés seront mis à jour automatiquement.\",\"offlineDesired\":\"Panneau hors ligne. Son affectation enregistrée est conservée et sera appliquée à sa reconnexion. Le profil en cours d’exécution n’est pas encore confirmé.\",\"reconcile\":\"Transférer la révision affectée à ce panneau\",\"reconcileResult\":\"Résultats du transfert reçus. Les panneaux affectés se mettent aussi à jour automatiquement ; vérifiez ci-dessous l’état d’exécution confirmé.\",\"migrate\":\"Copier l’inventaire du panneau dans la bibliothèque\",\"migration\":\"Actualiser le compte rendu de copie\",\"migrationComplete\":\"Copie complète de l’inventaire exporté.\",\"migrationIncomplete\":\"Copie incomplète. Les révisions locales conservées et les références de récupération sont indiquées ci-dessous.\",\"migrationBound\":\"La capture conserve les révisions d’origine et les références de récupération. Des réglages effectifs identiques peuvent partager un profil géré. Ce reçu n’est pas une sauvegarde complète et n’autorise pas la suppression des originaux sur le panneau.\",\"noMigration\":\"Aucun compte rendu de copie d’inventaire pour ce panneau.\",\"recovery\":\"Octets de récupération conservés\",\"chooseRecovery\":\"Choisir une version\",\"recoveryHelp\":\"Les octets de récupération sont conservés séparément des profils utilisables de la bibliothèque. L’export préserve exactement le YAML conservé ; il ne le valide, ne l’affecte ni ne l’active.\",\"export\":\"Exporter le YAML de récupération exact\",\"exported\":\"YAML de récupération exact exporté.\",\"storageLoading\":\"Chargement du stockage des profils…\",\"storageReady\":\"Le stockage des profils est accessible en écriture.\",\"storageReadOnly\":\"Le stockage des profils est en lecture seule. L’enregistrement et l’affectation sont désactivés. Les profils restent consultables et vérifiables.\",\"storageUnreadable\":\"Impossible de lire le stockage des profils. Les modifications centrales sont désactivées. Les profils fournis affichés ne représentent pas une bibliothèque vide et fonctionnelle. Rechargez après avoir restauré le stockage.\",\"conflict\":\"La bibliothèque a changé. Votre brouillon a été conservé et les affectations actualisées. Vérifiez l’état actuel, puis relancez explicitement l’action souhaitée.\",\"selection\":\"Choix du panneau\",\"stateAssigned\":\"Révision affectée\",\"stateUnassigned\":\"Aucune affectation\",\"stateAmbiguous\":\"L’affectation est ambiguë : plusieurs types de panneau ou valeurs par défaut correspondent. Vérifiez les types correspondants et les valeurs par défaut communes ; définissez une exception explicite pour le panneau si nécessaire.\",\"statePending\":\"En attente de mise à jour automatique du profil\",\"stateDelivered\":\"Révision transférée ; activation inchangée\",\"stateRefused\":\"Transfert refusé\",\"assignmentChanged\":\"Les affectations ont changé pendant le transfert. Les transferts terminés sont conservés ci-dessous. Les affectations actuelles ont été actualisées ; vérifiez-les avant de réessayer explicitement.\",\"validate\":\"Valider\",\"validating\":\"Validation du YAML…\",\"validationNeedsPanel\":\"La vérification nécessite un panneau connecté. Choisissez-en un sous « Vérifier sur ».\",\"valid\":\"Profil valide.\",\"incompatible\":\"Le profil n’est pas compatible ; corrigez les problèmes signalés.\",\"invalidProfile\":\"Profil non valide\",\"noIssues\":\"Aucun problème de validation.\",\"notValidated\":\"Pas encore vérifié. Le bouton « Vérifier » teste ce YAML sur le panneau sans l’enregistrer.\",\"yamlChanged\":\"Le YAML a changé. Vérifiez-le avant de l’enregistrer.\",\"yamlChangedIssue\":\"Le YAML a changé. Vérifiez-le à nouveau pour actualiser la liste des problèmes.\",\"lineColumn\":\"ligne {line}:{column}\",\"deliverSection\":\"Outils du panneau\",\"assignSection\":\"Valeur par défaut commune au type\",\"assignHelp\":\"Utilisez un profil partagé pour les panneaux correspondant au même type fourni. Enregistrer les modifications met automatiquement à jour tous les panneaux qui suivent ce profil.\",\"panelOverrideSection\":\"Utiliser un autre profil pour un seul panneau\",\"panelOverrideHelp\":\"Chaque panneau peut utiliser un autre profil complet. Choisissez la cible dans Outils du panneau, puis définissez son exception. La supprimer rétablit le profil partagé par défaut du type.\",\"effectiveTypeDefault\":\"Source effective : valeur par défaut commune au type\",\"effectivePanelOverride\":\"Source effective : exception du panneau\",\"effectiveUnassigned\":\"Source effective : aucune affectation\",\"effectiveAmbiguous\":\"Source effective : types correspondants non résolus\",\"effectiveUnavailable\":\"Source effective : non déterminée récemment\",\"selectAuto\":\"Utiliser la sélection automatique\",\"rollback\":\"Rétablir le profil\",\"selectAutoConfirm\":\"Utiliser la sélection automatique du profil sur {panel} ? L’application du panneau peut redémarrer.\",\"rollbackConfirm\":\"Rétablir le dernier profil fonctionnel de {panel} ? L’application du panneau peut redémarrer.\",\"automaticRecoveryUncertain\":\"Ce panneau n’indique pas quel profil sera utilisé par la sélection automatique. Le profil par défaut de Panel Assistant peut remplacer celui choisi par le panneau.\",\"centralRecoveryManaged\":\"Une affectation centrale ou la politique de profil par défaut peut prendre le pas sur cette action de récupération.\",\"recoverySection\":\"Migration et récupération\",\"validationTitle\":\"Validation\",\"comparedActive\":\"Comparaison avec le profil actif\",\"comparePending\":\"Vérifiez le YAML actuel pour le comparer au profil actif.\",\"compareNoChanges\":\"Aucun changement sémantique par rapport au profil actif.\",\"compareUnset\":\"(non défini)\",\"saveFollowers\":\"L’enregistrement met automatiquement à jour {count} panneaux suivant ce profil. Les panneaux hors ligne sont mis à jour à leur reconnexion.\",\"saveProfile\":\"L’enregistrement crée la révision suivante de ce profil partagé. Les panneaux qui l’utilisent se mettent à jour automatiquement.\",\"copyHelp\":\"Il s’agit d’une copie indépendante. Les panneaux suivant l’original conservent leur profil actuel.\",\"openProfileFirst\":\"Le profil n’est pas ouvert dans l’éditeur. Sélectionnez-le à nouveau pour l’envoyer.\",\"saveNew\":\"L’enregistrement ajoute un nouveau profil personnalisé.\",\"sharedReplaced\":\"Quelqu’un a modifié ou supprimé ce profil depuis son ouverture. Utilisez « Modifier une copie » pour conserver vos changements dans un nouveau profil, ou « Abandonner les modifications » pour charger la version actuelle.\",\"copyNeedsChange\":\"Ce YAML existe déjà comme profil personnalisé. Modifiez la copie avant de l’enregistrer ; les profils existants et les panneaux qui les suivent restent inchangés.\",\"revisionHistory\":\"Révision précédente (lecture seule) ; modifiez une copie pour l’utiliser séparément.\",\"followingSection\":\"Mises à jour automatiques des profils\",\"followingHelp\":\"Les profils fournis suivent automatiquement les mises à jour de la distribution. Les profils partagés suivent les modifications enregistrées. Seuls les panneaux en attente ou nécessitant une intervention sont affichés ici.\",\"desiredRevision\":\"Révision souhaitée\",\"appliedRevision\":\"Révision en cours d’exécution confirmée\",\"stateOffline\":\"En attente de reconnexion du panneau\",\"stateApplying\":\"Application du profil\",\"stateApplied\":\"Appliqué\",\"stateRejected\":\"Profil refusé ; dernier profil fonctionnel conservé\",\"stateRolledBack\":\"Profil rétabli ; dernier profil fonctionnel conservé\",\"stateUnsupported\":\"Une mise à jour de l’application du panneau est requise pour les profils automatiques\",\"stateError\":\"Échec de la mise à jour du profil\",\"stateUnknown\":\"Non confirmé\",\"noFollowers\":\"Aucun panneau disponible.\",\"discoveryActive\":\"Les règles de découverte des profils sont actives.\",\"discoveryPending\":\"Les règles de découverte des profils attendent leur démarrage.\",\"discoveryFailed\":\"Certaines règles de découverte des profils n’ont pas pu démarrer.\",\"discoverySection\":\"Découverte\",\"migrationGroups\":\"Des réglages effectifs identiques partagent un profil. Les révisions et libellés d’origine restent dans le reçu.\",\"sourceRevisions\":\"Révisions d’origine\",\"savedFollowing\":\"Profil enregistré. Les panneaux qui le suivent se mettent à jour automatiquement.\",\"historical\":\"Révision précédente\",\"editingShared\":\"Modification du profil partagé\",\"fleetHelp\":\"Commencez par les profils signalés par vos panneaux et leurs affectations enregistrées. Désactivez l’interrupteur pour parcourir le reste de la bibliothèque.\",\"fleetReading\":\"Lecture des profils de vos panneaux…\",\"fleetUnknown\":\"Certains panneaux n’ont pas pu être lus. Leur utilisation actuelle des profils est inconnue.\",\"fleetEmpty\":\"Aucun profil correspondant de la bibliothèque n’est signalé ou affecté. Désactivez l’interrupteur pour parcourir tous les profils ou copiez une révision du panneau dans la bibliothèque avec les outils du panneau.\",\"fleetOnlyOnPanel\":\"Cette révision exacte se trouve uniquement sur le panneau. Utilisez les outils du panneau pour la copier dans la bibliothèque.\",\"fleetCount\":\"Panneaux signalant ce profil : {count}\",\"usageSection\":\"Où ce profil est utilisé\",\"usageHelp\":\"Les profils signalés par les panneaux et les affectations enregistrées sont affichés séparément. La seule correspondance du matériel ne signifie pas qu’un profil est utilisé.\",\"usageNone\":\"Aucun panneau n’a signalé ce profil.\",\"usageFollowing\":\"Suivent ce profil\",\"usageLastObserved\":\"Dernier profil observé ; utilisation actuelle non confirmée\",\"updatesSummary\":\"Panneaux inscrits : {enrolled} sur {total} · à jour : {current} · en attente : {waiting} · nécessitant une intervention : {attention}\",\"updateSource\":\"Source de mise à jour\",\"sourceSupplied\":\"Profil fourni automatiquement\",\"sourceType\":\"Valeur partagée par défaut du type\",\"sourcePanel\":\"Dérogation par panneau\",\"sourceAssigned\":\"Affectation enregistrée\",\"sourceNotEnrolled\":\"Non inscrit\",\"stateCurrent\":\"À jour\",\"runningUnknown\":\"Profil en cours d’exécution non confirmé\",\"updateTarget\":\"Cible de mise à jour\",\"stateNotEnrolled\":\"Non inscrit\",\"effectiveSupplied\":\"Source effective : profil fourni par défaut automatiquement\",\"viewFleetOnly\":\"Uniquement les profils utilisés par vos panneaux\",\"panelsSection\":\"Vos panneaux\",\"panelsHelp\":\"Chaque panneau utilise automatiquement le profil adapté à son matériel, sauf si vous en choisissez un autre ici.\",\"panelsCount\":\"Panneaux\xA0: {count}\",\"panelsAttention\":\"Attention requise\xA0: {count}\",\"panelsOffline\":\"Hors ligne\xA0: {count}\",\"columnPanel\":\"Panneau\",\"columnProfile\":\"Profil\",\"columnState\":\"État\",\"profileFor\":\"Profil de {panel}\",\"automatic\":\"Automatique\",\"automaticNamed\":\"Automatique · {profile}\",\"everyType\":\"{profile} · tous les panneaux de type {type}\",\"stateUpToDate\":\"À jour\",\"stateRunning\":\"Actif\",\"offlineShort\":\"Hors ligne\",\"updatesOnReconnect\":\"Mise à jour à la reconnexion\",\"keptLastWorking\":\"Dernier profil fonctionnel conservé\",\"sendAgain\":\"Renvoyer\",\"editSection\":\"Modifier un profil\",\"profileMenu\":\"Profil\",\"groupUsed\":\"Utilisés par vos panneaux\",\"groupEarlier\":\"Versions précédentes de {profile}\",\"groupCustom\":\"Autres profils personnalisés\",\"groupSupplied\":\"Autres profils fournis\",\"readOnlyVersion\":\"Version {label} (lecture seule)\",\"usedBy\":\"Utilisé par {panels}.\",\"yamlLines\":\"YAML du profil · lignes\xA0: {count}\",\"openFull\":\"Ouvrir en plein écran\",\"closeFull\":\"Fermer le plein écran\",\"grip\":\"Faites glisser pour afficher plus de lignes\",\"deleteVersion\":\"Supprimer cette version…\",\"checkSection\":\"Vérifier sur un panneau\",\"checkOn\":\"Vérifier sur\",\"check\":\"Vérifier\",\"checkHelp\":\"Le panneau teste le profil sans l’enregistrer ni l’utiliser.\",\"sendSection\":\"Envoyer\",\"saveNothing\":\"Rien à enregistrer pour le moment.\",\"tryOn\":\"Essayer sur {panel}\",\"tryOnHelp\":\"Fait passer {panel} à ce profil. Les autres panneaux conservent le leur. Annulez ce changement sous « Vos panneaux ».\",\"tryNeedsSave\":\"Enregistrez d’abord le profil.\",\"useForType\":\"Utiliser pour tous les panneaux de type {type}\",\"useForTypeHelp\":\"Les panneaux dotés de ce matériel qui utilisent leur profil automatique passent à ce profil. Ceux pour lesquels vous avez choisi un profil conservent le leur.\",\"stopForType\":\"Ne plus utiliser pour tous les panneaux de type {type}\",\"stopForTypeHelp\":\"Ces panneaux reviennent à leur profil automatique.\",\"noType\":\"Ouvrez un profil pour l’utiliser sur tous les panneaux dont le matériel correspond.\",\"toolsSub\":\"· profils installés sur un panneau\",\"toolsPanel\":\"Panneau\",\"refresh\":\"Actualiser\",\"installedNone\":\"Aucun profil n’est actif ni ne correspond au matériel de ce panneau.\",\"installedOffline\":\"{panel} est hors ligne.\",\"installedReading\":\"Lecture des données de {panel}…\",\"chipRunning\":\"Actif\",\"chipSwitching\":\"Activation en cours\",\"chipLastRunning\":\"Actif au dernier relevé\",\"chipLastSwitching\":\"Activation en cours au dernier relevé\",\"rowAuto\":\"choisi automatiquement pour ce matériel\",\"rowPinned\":\"choisi pour ce panneau\",\"rowMatches\":\"correspond à ce matériel\",\"copyToLibrary\":\"Copier dans la bibliothèque\",\"useThis\":\"Utiliser ce profil\",\"matchedOn\":\"Critères remplis\xA0: {predicates}\",\"matchPredicate\":\"{field}, {actual} (règle\xA0: {operator} «\xA0{value}\xA0»)\",\"matchProductName\":\"nom du produit\",\"matchModel\":\"modèle\",\"matchDevice\":\"appareil\",\"matchEquals\":\"est égal à\",\"matchStartsWith\":\"commence par\",\"matchContains\":\"contient\",\"panelFacts\":\"Ce panneau indique le nom de produit {product}, le modèle {model} et l’appareil {device}. Ces données servent à trouver les profils fournis qui correspondent.\",\"lastReply\":\"Dernière réponse du panneau\",\"recoveryTitle\":\"Récupération\",\"recoverySub\":\"· en cas de problème avec le profil d’un panneau\",\"recoveryFor\":\"Pour {panel} (sélectionné sous « Vérifier sur » et « Outils du panneau »). Chacune de ces actions peut redémarrer l’application du panneau.\",\"goAutomatic\":\"Revenir à la sélection automatique\",\"rollBackLast\":\"Rétablir le dernier profil fonctionnel\",\"previousVersions\":\"Versions précédentes\",\"openInEditor\":\"Ouvrir dans l’éditeur\",\"previousHelp\":\"Ouvre la version sous « Modifier un profil » comme un nouveau profil non enregistré. Rien ne change tant que vous ne l’enregistrez pas.\",\"openedCopy\":\"Ouvert comme un nouveau profil non enregistré. Rien ne change tant que vous ne l’enregistrez pas.\",\"runsProfile\":\"Utilise {profile}\",\"lastRanProfile\":\"Profil actif au dernier relevé\xA0: {profile}\",\"rowSelected\":\"choisi pour ce panneau, pas encore actif\",\"chooseTypeHelp\":\"Choisissez le matériel auquel ce profil personnalisé est destiné.\"}"),
		backups: {
			reclaimPending: "Le nettoyage des sauvegardes du panneau est en attente.",
			reclaimCompleted: "Le nettoyage des sauvegardes du panneau est terminé.",
			reclaimRetained: "Les fichiers de sauvegarde locaux ont été conservés sur le panneau.",
			reclaimFailed: "Le nettoyage des sauvegardes du panneau n’a pas pu se terminer.",
			reclaimBytes: "{size} ont été libérés sur le panneau.",
			reclaimBusy: "Le panneau est occupé.",
			reclaimOffline: "Le panneau est hors ligne.",
			reclaimUnsupported: "Cette version de l’application du panneau ne prend pas en charge le nettoyage.",
			reclaimChanged: "La sauvegarde locale a changé avant le nettoyage.",
			reclaimLocalRecovery: "Le panneau a encore besoin d’une copie de récupération locale.",
			reclaimAmbiguous: "La sauvegarde locale n’a pas pu être vérifiée.",
			reclaimDeleteFailed: "Le panneau n’a pas pu supprimer la sauvegarde locale.",
			reclaimCentralUnavailable: "La copie de récupération dans Home Assistant n’a pas pu être vérifiée.",
			reclaimExpired: "La demande de nettoyage a expiré.",
			reclaimReadOnly: "Le stockage du panneau est en lecture seule.",
			reclaimTransferFailed: "La sauvegarde locale n’a pas pu être copiée vers Home Assistant.",
			recoveryFiles: "Fichiers de récupération manuelle",
			recoveryFilesHelp: "Téléchargez un fichier SQLite pour une récupération manuelle.",
			backupPinned: "Cette sauvegarde est encore nécessaire pour nettoyer les sauvegardes du panneau.",
			intro: "Panel Assistant sauvegarde les paramètres de chaque panneau tous les jours, à chaque modification et avant chaque mise à jour de l’application. Vous pouvez rétablir l’état précédent d’un panneau ou configurer un nouveau panneau à partir de la sauvegarde de l’ancien.",
			loading: "Lecture des sauvegardes…",
			loadFailed: "Impossible de lire les sauvegardes.",
			noPanels: "Aucun panneau n’a encore été ajouté.",
			removed: "Supprimé",
			removedPanelName: "{panel} (supprimé)",
			lastBackup: "Dernière sauvegarde\xA0: {time} · {reason}",
			noBackups: "Aucune sauvegarde pour le moment",
			automaticBackupsUnavailable: "Les sauvegardes automatiques nécessitent une application de panneau connectée capable de sauvegarder sans confirmation. L’option « Sauvegarder maintenant » peut demander une confirmation sur le panneau.",
			whenBackedUp: "La première sauvegarde se fera lors de la prochaine vérification quotidienne. Pour la créer tout de suite, choisissez «\xA0Sauvegarder maintenant\xA0».",
			checkStored: "Dernière vérification\xA0: {time} · Les paramètres avaient changé, une sauvegarde a donc été conservée.",
			checkUnchanged: "Dernière vérification\xA0: {time} · Aucun changement.",
			checkFailed: "Dernière vérification\xA0: {time} · Le panneau n’a pas pu être sauvegardé.",
			notChecked: "Pas encore vérifié",
			spaceUsed: "Les sauvegardes de ce panneau occupent {size}.",
			removedNote: "Supprimé de Home Assistant le {removed}. Ses sauvegardes seront supprimées le {due}. D’ici là, vous pouvez en utiliser une pour restaurer un nouveau panneau.",
			triggerScheduled: "Sauvegarde quotidienne",
			triggerChange: "Modification des paramètres",
			triggerBeforeUpdate: "Avant une mise à jour de l’application",
			triggerBeforeRestore: "Avant une restauration",
			triggerManual: "Sauvegarde manuelle",
			backupsOne: "1 sauvegarde conservée",
			backupsMany: "{count} sauvegardes conservées",
			appBuild: "Build {build} de l’application",
			backUpNow: "Sauvegarder maintenant",
			backingUp: "Sauvegarde en cours…",
			backedUp: "Sauvegarde effectuée.",
			backUpFailed: "Impossible de sauvegarder le panneau. Il doit être connecté à Home Assistant.",
			download: "Télécharger",
			downloadFailed: "Impossible de télécharger la sauvegarde.",
			restore: "Restaurer…",
			delete: "Supprimer",
			deleteConfirm: "Supprimer la sauvegarde du {time}\xA0? Cette action est irréversible.",
			deleted: "Sauvegarde supprimée.",
			deleteFailed: "Impossible de supprimer la sauvegarde.",
			notKept: "Cette sauvegarde n’est plus disponible.",
			fromAnother: "Restaurer à partir d’un autre panneau",
			fromAnotherHelp: "Si ce panneau en remplace un autre, vous pouvez le configurer à partir de la sauvegarde de l’ancien.",
			chooseBackup: "Choisir une sauvegarde",
			restoreTitle: "Restaurer {panel} à partir de sa sauvegarde du {time}\xA0?",
			restoreTitleOther: "Restaurer {panel} à partir de la sauvegarde de {source} du {time}\xA0?",
			previewing: "Vérification auprès de {panel} des changements qu’entraînerait cette sauvegarde…",
			previewNoSummary: "Le panneau n’a pas fourni de résumé des changements.",
			previewSettings: "Paramètres à restaurer\xA0: {count}",
			previewProfiles: "Profils du panneau à restaurer\xA0: {count}",
			previewWakeWords: "Mots d’activation à restaurer\xA0: {count}",
			previewCompanion: "La session ouverte dans l’application Home Assistant Companion serait rétablie.",
			previewSkipped: "Éléments ignorés, car ils ne s’appliquent pas à ce panneau\xA0: {items}",
			previewRestart: "Le panneau redémarrera pour terminer la restauration.",
			previewStateUnavailable: "Une partie de l’état enregistré n’a pas pu être lue dans cette sauvegarde. Cette partie restera telle quelle.",
			restoreSafety: "Avant la restauration, Panel Assistant sauvegarde l’état actuel de {panel} afin de pouvoir rétablir l’état précédent.",
			restoreNow: "Restaurer maintenant",
			cancel: "Annuler",
			close: "Fermer",
			restoring: "Sauvegarde de {panel} avant sa restauration…",
			restoreStarted: "{panel} restaure la sauvegarde.",
			restoreNotBackedUp: "Le panneau n’a pas pu être sauvegardé au préalable. Rien n’a donc été restauré.",
			restoreRefused: "Le panneau n’a pas restauré la sauvegarde\xA0: {reason}",
			restoreFailed: "Impossible de lancer la restauration. Aucun changement n’a été effectué.",
			notConnected: "Le panneau doit être connecté à Panel Assistant pour lancer la restauration. Aucun changement n’a été effectué.",
			panelBusy: "Le panneau effectue une autre opération, par exemple une mise à jour. Aucun changement n’a été effectué. Réessayez une fois l’opération terminée.",
			previewFailed: "Le panneau n’a pas pu prévisualiser cette sauvegarde. Aucun changement n’a été effectué. Le panneau doit être connecté à Home Assistant."
		},
		overview: {
			empty: "Aucun panneau n’est encore associé à Home Assistant.",
			summaryPanels: "{count} panneaux",
			summaryPanelsOne: "{count} panneau",
			summaryOnline: "{count} en ligne",
			summaryAttention: "{count} nécessitent une intervention",
			summaryAttentionOne: "{count} nécessite une intervention",
			summaryRestarting: "{count} en cours de redémarrage",
			summaryOffline: "{count} hors ligne",
			statusOnline: "En ligne",
			statusConnected: "Connecté",
			statusAttention: "Intervention requise",
			statusOffline: "Hors ligne",
			statusNotLoaded: "Non chargé",
			statusRestarting: "Redémarrage en cours",
			status_another_home_assistant: "Session ouverte sur un autre Home Assistant",
			status_cannot_reach_home_assistant: "Impossible de joindre Home Assistant",
			status_certificate_untrusted: "Le panneau ne fait pas confiance au certificat de Home Assistant",
			status_not_signed_in: "Aucune session ouverte sur Home Assistant",
			restart_update: "Mise à jour en cours · de retour dans environ une minute",
			restart_settings: "Application des paramètres · de retour sous peu",
			restart_recovery: "Récupération en cours · de retour sous peu",
			restart_reboot: "Redémarrage du système · de retour dans environ une minute",
			repairOpen: "Une correction est ouverte pour ce panneau",
			moreRepairs: "{text} (+{count})",
			fix: "Corriger",
			app: "Appli",
			update: "mise à jour {version}",
			updateOpen: "Ouvrir cette mise à jour pour l’installer",
			address: "Adresse",
			up: "Durée de fonctionnement",
			lastSeen: "Dernier contact",
			ago: "il y a {time}",
			cpu: "CPU",
			memory: "Mémoire",
			soc: "SoC",
			wifi: "Wi-Fi",
			screen: "Écran",
			brightness: "Luminosité",
			off: "éteint",
			dashboard: "Tableau de bord",
			dashboardTitle: "Affiche le tableau de bord ou le recharge s’il est déjà affiché",
			identify: "Identifier",
			identifying: "Identification en cours…",
			view: "Afficher et contrôler",
			viewOnly: "Afficher",
			reboot: "Redémarrer",
			rebootNow: "Redémarrer maintenant",
			cancel: "Annuler",
			failed: "Impossible de joindre {panel}. Rien n’a été modifié.",
			whyOffline: "Les commandes seront à nouveau disponibles lorsque le panneau se reconnectera.",
			whyRestarting: "Les commandes seront à nouveau disponibles lorsque le panneau sera de nouveau opérationnel.",
			whyNoSession: "Les commandes seront à nouveau disponibles lorsque le panneau se connectera à Panel Assistant.",
			refresh: "↻ Actualiser",
			close: "Fermer",
			back: "← Retour",
			launcher: "Accueil Android",
			androidSettings: "Paramètres Android",
			capturing: "Capture de l’écran en cours…",
			tapHint: "Cliquez sur l’image pour toucher l’écran du panneau à cet endroit.",
			viewOnlyHint: "Ce panneau peut afficher son écran, mais il n’accepte pas les appuis à distance.",
			shotFailed: "Le panneau n’a pas envoyé de capture d’écran. Essayez « Actualiser ».",
			sendingTap: "Envoi de l’appui…",
			tapDone: "Appui envoyé. Capture d’écran actualisée.",
			tapUnknown: "L’effet de l’appui est inconnu. Capture de l’écran en cours…",
			tapUnknownDone: "L’effet de l’appui est inconnu. Voici l’écran actuel du panneau.",
			sending: "Envoi en cours…",
			sentShort: "Envoyé.",
			sent: "Envoyé. Capture de l’écran en cours…",
			sentDone: "Envoyé. Capture d’écran actualisée.",
			commandFailed: "Le panneau n’a pas exécuté la commande. Rien n’a été modifié."
		}
	},
	it: {
		sidebar: {
			reportOpen: "Invia allo sviluppatore",
			reportDisclosure: "Con l’invio, i dati del pannello e gli avvisi recenti disponibili vengono condivisi con lo sviluppatore tramite un servizio di assistenza privato.",
			reportPreview: "Anteprima del rapporto",
			reportCopy: "Copia rapporto",
			reportReference: "Riferimento del rapporto",
			reportCopyReference: "Copia riferimento",
			reportClose: "Chiudi",
			reportSend: "Invia",
			reportLoading: "Preparazione del rapporto…",
			reportSending: "Invio del rapporto…",
			reportSent: "Rapporto inviato.",
			reportRefresh: "Il rapporto non è più disponibile. Chiudi e riapri questa finestra di dialogo per aggiornarlo.",
			reportLoadFailed: "Impossibile preparare il rapporto. Chiudi e riapri questa finestra di dialogo per riprovare.",
			reportSendFailed: "Impossibile inviare il rapporto. Seleziona «Invia» per riprovare.",
			reportCopied: "Copiato negli appunti.",
			reportSelected: "Il testo è selezionato. Usa il comando di copia del dispositivo.",
			title: "Panel Assistant",
			versionLabel: "{version} build {build}",
			menu: "Apri la navigazione",
			choosePanel: "Pannello",
			more: "Altre opzioni",
			addPanel: "Aggiungi pannello",
			integrationSettings: "Impostazioni dell’integrazione",
			device: "Dispositivo Home Assistant di questo pannello",
			showDevice: "Mostra dispositivo",
			github: "GitHub",
			unreachable: "non raggiungibile",
			connectionDetails: "Dettagli della connessione",
			connectionPoll: "Ultimo controllo di disponibilità riuscito: {time} ({age}).",
			connectionNoPoll: "Non è stato registrato alcun controllo di disponibilità riuscito.",
			connectionSessionUp: "Il pannello ha una sessione attiva con Home Assistant.",
			connectionSessionDown: "Il pannello non ha una sessione attiva con Home Assistant.",
			connectionAttempt: "Home Assistant ha provato a contattare {address}: {outcome}.",
			connectionNoAttempt: "Non è stato registrato alcun controllo diretto di disponibilità per l’indirizzo attuale.",
			connectionSeconds: "{count} s fa",
			connectionMinutes: "{count} min fa",
			connectionHours: "{count} h fa",
			connectionDays: "{count} d fa",
			connectionTimeout: "il tempo di attesa del controllo di disponibilità è scaduto",
			connectionRefused: "la connessione è stata rifiutata",
			connectionTls: "la connessione sicura non è riuscita",
			connectionDns: "impossibile risolvere l’indirizzo",
			connectionInvalid: "il controllo di disponibilità ha ricevuto una risposta non valida",
			connectionIdentity: "il dispositivo che ha risposto non corrisponde a questo pannello",
			connectionFailed: "il controllo di disponibilità non è riuscito",
			connectionAnswered: "il pannello ha risposto al controllo di disponibilità",
			restarting: "Riavvio in corso ({reason})",
			restartingNext: "Questo pannello tornerà disponibile automaticamente. Non è necessario aggiornare la pagina.",
			not_loaded: "non caricato",
			opening: "Apertura di {panel}…",
			loadingHint: "Un momento",
			empty: "Non è ancora collegato alcun pannello.",
			failed: "Non è stato possibile aprire il pannello. Riproveremo tra poco.",
			admin: "Questa pagina deve essere aperta da un amministratore.",
			unreachableBody: "Home Assistant non riesce a raggiungere questo pannello al momento.",
			notLoadedBody: "Questo pannello non è caricato in Home Assistant.",
			closed: "Questo pannello è stato chiuso.",
			frameTitle: "Interfaccia del pannello",
			picklesStory: "Pickles il panda è scappato e sta creando scompiglio. È lento e testardo, quindi potrebbe volerci un momento per riportarlo indietro.",
			unreachableNext: "Controlla che il pannello sia acceso e connesso alla tua rete.",
			notLoadedNext: "Apri Impostazioni dell’integrazione per controllare la connessione di questo pannello.",
			failedNext: "Attendi un momento mentre riproviamo, oppure scegli un altro pannello.",
			closedNext: "Scegli un altro pannello, oppure attendi che questo pannello si riconnetta.",
			pillOpening: "Apertura",
			pillUnreachable: "Non raggiungibile",
			pillNotLoaded: "Non caricato",
			pillRetrying: "Nuovo tentativo",
			pillClosed: "Chiuso"
		},
		updateIndicator: {
			updateStatus: "Aggiornamenti di Panel Assistant",
			updatePrereleaseOn: "Le versioni preliminari sono abilitate.",
			updatePrereleaseOff: "Le versioni preliminari sono disabilitate.",
			updatePrereleaseDisabled: "Nella sezione Entità disabilitate della pagina del dispositivo HACS, apri Versione preliminare. Nelle impostazioni dell’entità, attiva Abilitata e seleziona Aggiorna. Quando compare l’interruttore Versione preliminare, attivalo.",
			updatePrereleaseUnknown: "Lo stato delle versioni preliminari non è disponibile.",
			updateOpenStore: "Apri le impostazioni dello store",
			updateOpenHacsDevice: "Apri dispositivo HACS",
			updateAvailable: "Panel Assistant {version} è disponibile",
			updateInstalling: "Installazione di Panel Assistant {version} in corso…",
			updateCurrent: "Hai la versione {version}.",
			updateNotes: "Note di rilascio",
			updateInstall: "Installa…",
			updateRestartTitle: "Riavvia Home Assistant per completare l’aggiornamento",
			updateRestartDetail: "La versione {installed} è installata, ma la versione {loaded} rimane in esecuzione fino al riavvio di Home Assistant.",
			updateRestart: "Riavvia…",
			updateRestartConfirm: "Riavviare Home Assistant ora? Non sarà disponibile durante il riavvio.",
			updateRestartNow: "Riavvia",
			updateCancel: "Annulla",
			updateRestartFailed: "Home Assistant non si è riavviato: {error}"
		},
		haInstall: {
			title: "Installa Panel Assistant su un pannello",
			introduction: "Collega il pannello a questo computer con un cavo USB. Una nuova finestra lo troverà e installerà l’app.",
			release: "Versione",
			loading: "Caricamento delle versioni…",
			catalogError: "Non è stato possibile caricare l’elenco delle versioni.",
			empty: "Non ci sono ancora versioni disponibili. Riprova più tardi.",
			choose: "Versione consigliata",
			otherVersions: "Scegli un’altra versione",
			testing: "versione di prova",
			devBuild: "svil.",
			retry: "Riprova",
			start: "Continua",
			cancel: "Annulla",
			ready: "",
			unavailable: "Il programma di installazione non è disponibile. Aggiorna Panel Assistant, poi riprova.",
			admin: "Chiedi a un amministratore di Home Assistant di installare i pannelli.",
			waiting: "Continua nella nuova finestra.",
			preparing: "Preparazione dell’app…",
			downloading: "Preparazione dell’app…",
			verifying: "Preparazione dell’app…",
			verified: "Continua nella nuova finestra.",
			installed: "Panel Assistant è installato. Completa la configurazione del pannello nella finestra che hai aperto per l'installazione, poi chiudi questa scheda.",
			cancelled: "Annullato.",
			popup_blocked: "Il browser ha bloccato la nuova finestra. Consenti i popup per questa pagina, poi premi Continua.",
			invalid_request: "Scegli prima una versione.",
			failed: "L’operazione non è riuscita. Premi Continua per riprovare."
		},
		installer: {
			title: "Configura il tuo pannello",
			preparing: "Preparazione dell’app…",
			preparingSlow: "La preparazione dell’app è ancora in corso. Tieni aperta la scheda di Home Assistant.",
			connectHeading: "Collega il tuo pannello",
			connectBody: "Collega il pannello a questo computer con un cavo USB, poi premi Trova il mio pannello.",
			usbDebugging: "Il debug USB deve essere attivo nelle impostazioni sviluppatore del pannello.",
			usbDebuggingHelp: "Come attivarlo",
			connect: "Trova il mio pannello",
			allowHeading: "Autorizza questo computer",
			allowBody: "Sul pannello, seleziona «Consenti sempre da questo computer» e tocca Consenti, così Panel Assistant potrà aggiornarlo in seguito senza il cavo.",
			checkingPanel: "Verifica del pannello…",
			confirmHeading: "Pronto per l’installazione",
			confirmBody: "Questa operazione installa l’app e la imposta come schermata iniziale del pannello. Panel Assistant non rimuove né disattiva le altre app.",
			install: "Installa",
			restartedDifferentVersion: "Un precedente tentativo di installazione usava una versione diversa. Quel tentativo è stato accantonato.",
			alreadyInstalledHeading: "Già installata",
			alreadyInstalledBody: "Questa versione è già sul pannello. Continua per completare la configurazione; non viene copiato o reinstallato nulla.",
			continueSetup: "Continua",
			progressHeading: "Installazione in corso",
			stepCopying: "Copia dell’app sul pannello…",
			stepFinishingCopy: "Completamento della copia…",
			stepInstalling: "Installazione…",
			stepStarting: "Avvio dell’app…",
			stepPermissions: "Assegnazione all’app di ciò che le serve per funzionare…",
			stepOpening: "Apertura della configurazione del pannello…",
			stepWebView: "Aggiornamento del motore del browser del pannello…",
			stepWebViewUpdated: "Il motore del browser del pannello è aggiornato.",
			stepWebViewKept: "Il motore del browser del pannello è stato lasciato invariato.",
			keepConnected: "Lascia il cavo collegato fino al termine dell’operazione.",
			doneHeading: "Installata",
			doneOpening: "Apertura della configurazione del pannello…",
			doneManual: "Completa la configurazione sullo schermo del pannello.",
			openSetup: "Apri la configurazione del pannello",
			errorHeading: "L’operazione non è riuscita",
			tryAgain: "Riprova",
			backToHa: "Torna a Home Assistant",
			details: "Dettagli per l’assistenza",
			unsupported: "Questo browser non può comunicare con dispositivi USB. Apri questa pagina in Chrome o Edge su un computer.",
			handoffFailure: "Non è stato possibile recuperare l’app da Home Assistant. Torna a Home Assistant e ricomincia.",
			noSelection: "Non è stato scelto alcun pannello. Premi Trova il mio pannello e sceglilo dall’elenco, oppure prova un altro cavo: alcuni cavi alimentano il pannello ma non trasmettono dati.",
			connectionTimeout: "Il pannello non ha risposto. Controlla che il cavo sia ben inserito, oppure cambialo: un cavo può alimentare il pannello senza trasmettere dati.",
			disconnected: "Il pannello è stato scollegato. Ricollegalo, attendi che si avvii, poi premi Riprova.",
			cancelled: "Annullato.",
			pageClosed: "La pagina è stata chiusa.",
			progress: "Avanzamento",
			installProgress: "Avanzamento dell’installazione",
			licenses: "Licenze di terze parti",
			doneAnotherHomeAssistant: "Su questo pannello è attivo l'accesso a un altro Home Assistant. Cambia Home Assistant ed esegui l'accesso sul pannello per collegarlo qui.",
			reconnectedHeading: "Panel Assistant raggiunge di nuovo questo pannello",
			reconnectedBody: "Questo pannello ha già l'app, quindi non è stato installato nulla. Home Assistant ora può aggiornarla tramite la tua rete."
		},
		errors: {
			installErrorGeneric: "Si è verificato un problema. Lascia il pannello collegato e premi Riprova.",
			installErrorUsbBusy: "Un’altra app sta usando la connessione USB. Chiudi le altre app che usano la connessione USB del pannello, poi premi Riprova.",
			installErrorBusy: "Il pannello è impegnato in un’altra installazione. Attendi un minuto, poi riprova.",
			installErrorStorage: "Questo browser non è riuscito a salvare l’avanzamento. Consenti a questo sito di memorizzare dati, poi riprova.",
			installErrorTarget: "È stato collegato un pannello diverso. Collega lo stesso pannello e riprova.",
			installErrorArtifact: "Non è stato possibile verificare il download dell’app. Torna a Home Assistant e ricomincia.",
			installErrorNotClean: "L’app è già presente su questo pannello. Aggiornala da Home Assistant.",
			installErrorIncompatible: "Questo pannello non può eseguire questa versione dell’app.",
			installErrorConnection: "La connessione al pannello si è interrotta. Lascialo collegato e premi Riprova.",
			installErrorHealth: "L’app è installata ma non si è ancora avviata. Attendi un momento, poi riprova.",
			installErrorPermissions: "L’app è installata, ma non è stato possibile confermarne le autorizzazioni. Riprovare è sicuro: lascia il pannello collegato e premi Riprova."
		},
		journey: {
			version: "Versione",
			connect: "Collega",
			install: "Installa",
			setup: "Configura"
		},
		sidebarReason: {
			update: "aggiornamento",
			settings: "impostazioni",
			recovery: "ripristino",
			reboot: "riavvio di sistema"
		},
		support: {
			stopped: "Interrotto",
			cause: "Causa",
			failedCheck: "Controllo non riuscito",
			error: "Errore",
			release: "Versione",
			panel: "Pannello",
			copied: "Copiato",
			savedProgress: "Avanzamento salvato",
			earlierCopy: "Copia precedente",
			stagedCopy: "Copia preparata",
			setAside: "Accantonato",
			alreadyInstalled: "Già installata",
			permissions: "Autorizzazioni",
			setupAddress: "Indirizzo di configurazione",
			setupHandover: "Passaggio alla configurazione",
			displaySizing: "Dimensioni di visualizzazione e del testo",
			networkAdb: "ADB di rete",
			copiedDetail: "{bytes} byte inviati; in attesa della conferma del pannello",
			none: "nessuno",
			setupMissing: "non trovato; la configurazione prosegue sul pannello",
			webview: "WebView"
		},
		allPanels: {
			menu: "Menù",
			allPanels: "Tutti i pannelli",
			panelsGroup: "Pannelli",
			tabOverview: "Panoramica",
			tabSettings: "Impostazioni",
			tabLogs: "Registri",
			logsCard: "Registri dei pannelli",
			logsCardHelp: "Una destinazione e un livello di registro comuni a tutti i pannelli, compresi quelli aggiunti in seguito. Quando la destinazione è impostata su «Disattivato», la scheda Registri mostra le nuove righe in tempo reale solo finché resta aperta.",
			logsHelp: "Informazioni sui log dei pannelli",
			close: "Chiudi",
			descDestination: "Dove ogni pannello invia i propri log.",
			descHost: "Nome o indirizzo del server Syslog, oppure l'URL HTTP completo.",
			descPort: "Porta Syslog su quel server.",
			descAlso: "Conserva una copia anche in Home Assistant.",
			descAppLevel: "Gravità minima dei messaggi dell'app da inviare.",
			descSystemLevel: "Gravità minima dei messaggi Android da inviare.",
			destination: "Destinazione",
			destinationOff: "Disattivato",
			destinationHomeAssistant: "Registro di Home Assistant",
			destinationUdp: "Syslog (UDP)",
			destinationTcp: "Syslog (TCP)",
			destinationHttp: "HTTP",
			destinationSaved: "{endpoint} ({protocol}), salvato su {panel}",
			host: "Host o URL HTTP",
			port: "Porta",
			alsoHomeAssistant: "Scrivi anche nel registro di Home Assistant",
			appLevel: "Livello di registro dell’app",
			systemLevel: "Livello di registro del sistema",
			levelOff: "Disattivato",
			levelVerbose: "Dettagliato",
			levelDebug: "Debug",
			levelInfo: "Informazioni",
			levelWarning: "Avviso",
			levelError: "Errore",
			levelFatal: "Fatale",
			saving: "Salvataggio…",
			saved: "Salvato. I pannelli che inviano registri si riconnettono per applicare la nuova impostazione.",
			errorHost: "Inserisci un host o un URL HTTP.",
			errorSaved: "Quella destinazione salvata non è più disponibile. Scegline un’altra.",
			errorInvalid: "Controlla host, URL e porta.",
			errorFailed: "Panel Assistant non ha salvato l’impostazione. Riprova.",
			filterPanel: "Pannello",
			filterSource: "Origine",
			filterPriority: "Livello minimo",
			sourceAll: "Tutte le origini",
			sourceApp: "App",
			sourceSystem: "Sistema",
			sourceConsole: "Console del browser",
			logsOff: "Quando la destinazione dei registri è impostata su «Disattivato», questa scheda mostra le nuove righe in tempo reale solo finché resta aperta. Scegli una destinazione nelle Impostazioni per conservarle.",
			logsNotConnected: "{panel} non è connesso, quindi al momento non invia registri.",
			logsNotOffered: "{panel} esegue un’app che non invia i propri registri a Panel Assistant.",
			openSettings: "Modifica nelle Impostazioni",
			logsHint: "Righe ricevute da Panel Assistant da ciascun pannello dall’avvio di Home Assistant, dalle più recenti, fino a 500 per pannello. Non vengono salvate.",
			logsEmpty: "Nessuna riga di registro al momento. Le nuove righe appaiono qui quando i pannelli le inviano.",
			tabEntities: "Filtro delle entità",
			tabProfiles: "Profili",
			tabBackups: "Backup",
			pause: "Pausa",
			resume: "Riprendi",
			clear: "Cancella",
			follow: "Segui le nuove righe",
			filterText: "Filtra righe",
			searchCard: "Pannelli noti ad altre app",
			searchLabel: "Cercali dopo l'avvio di Home Assistant",
			descSearch: "Una sola volta, 15 minuti dopo l'avvio di Home Assistant e solo mentre è inattivo, Panel Assistant controlla i dispositivi noti a Fully Kiosk, Shelly, ESPHome e all'app Home Assistant Companion e propone i pannelli trovati nella sezione Rilevati. Gli indirizzi già aggiunti non vengono contattati. Aprendo Aggiungi integrazione vengono sempre cercati.",
			searchSaved: "Salvato.",
			descriptions: "Descrizioni",
			gesturesCard: "Gesti",
			gestureAbout: "Informazioni su {gesture}",
			gestureNothing: "Nessuna azione",
			gestureAdd: "Aggiungi un gesto",
			gestureAddDesc: "Edges, two fingers, held corners and the wave. One-finger swipes and taps stay with the dashboard's cards. Fixed on every panel: bottom edge swipe up (navigation bar), seven taps top-left (unlock) and touch to wake.",
			gestureChoose: "Scegli…",
			gestureRunsInHa: "Viene eseguito in Home Assistant con il nome e l’area di questo pannello.",
			gestureHelpHa: "Gli script, le automazioni, le azioni per le aree e l’evento del gesto vengono eseguiti in Home Assistant con il nome del pannello, la sua area e il gesto. La stessa scelta funziona così in ogni stanza.",
			gestureDiffers: "Diverso",
			gestureDiffersLine: "{panel}: {action}.",
			gestureReset: "Ripristina",
			gestureResetLabel: "Ripristina {gesture} su {panel} al valore di «Tutti i pannelli»",
			gestureSaved: "Salvato. I pannelli connessi applicano subito l’impostazione, gli altri alla prossima connessione.",
			gestureResetDone: "Ripristinato. Il pannello usa di nuovo l’impostazione di «Tutti i pannelli».",
			gestureErrorPanel: "Il pannello non è connesso, quindi non puoi ripristinare la sua impostazione ora.",
			gestureErrorRefused: "Il pannello non ha ripristinato la propria impostazione. Riprova.",
			gestureTriggerEdgeTop: "Scorri verso il basso dal bordo superiore",
			gestureDescEdgeTop: "Parti a non più di 24 dp dal bordo superiore e scorri verso il basso.",
			gestureTriggerEdgeLeft: "Scorri verso l’interno dal bordo sinistro",
			gestureDescEdgeLeft: "Scorri con un dito a partire dal bordo sinistro.",
			gestureTriggerEdgeRight: "Scorri verso l’interno dal bordo destro",
			gestureDescEdgeRight: "Scorri con un dito a partire dal bordo destro.",
			gestureTriggerTwoLeft: "Scorri a sinistra con due dita",
			gestureDescTwoLeft: "In qualsiasi punto della plancia.",
			gestureTriggerTwoRight: "Scorri a destra con due dita",
			gestureDescTwoRight: "In qualsiasi punto della plancia.",
			gestureTriggerTwoUp: "Scorri verso l’alto con due dita",
			gestureDescTwoUp: "In qualsiasi punto della plancia.",
			gestureTriggerTwoDown: "Scorri verso il basso con due dita",
			gestureDescTwoDown: "In qualsiasi punto della plancia.",
			gestureTriggerTwoDoubleTap: "Doppio tocco con due dita",
			gestureDescTwoDoubleTap: "In qualsiasi punto della plancia.",
			gestureTriggerHoldTopLeft: "Tieni premuto l’angolo in alto a sinistra",
			gestureDescHoldTopLeft: "Circa un secondo. Sette tocchi rapidi in questo punto permettono ancora di sbloccare la plancia.",
			gestureTriggerHoldTopRight: "Tieni premuto l’angolo in alto a destra",
			gestureDescHoldTopRight: "Circa un secondo.",
			gestureTriggerHoldBottomLeft: "Tieni premuto l’angolo in basso a sinistra",
			gestureDescHoldBottomLeft: "Circa un secondo.",
			gestureTriggerHoldBottomRight: "Tieni premuto l’angolo in basso a destra",
			gestureDescHoldBottomRight: "Circa un secondo.",
			gestureTriggerWave: "Passa la mano a schermo spento",
			gestureDescWave: "Passa una mano davanti al pannello quando lo schermo è spento. Solo per i pannelli con sensore di prossimità.",
			gestureGroupNavigation: "Navigazione",
			gestureGroupDashboards: "Plance",
			gestureGroupScreen: "Schermo",
			gestureGroupPanel: "Pannello",
			gestureGroupCameras: "Telecamere",
			gestureGroupAssist: "Assist",
			gestureGroupScripts: "Script",
			gestureGroupAutomations: "Automazioni",
			gestureGroupArea: "Area di questo pannello",
			gestureGroupHomeAssistant: "Home Assistant",
			gestureGroupMedia: "Multimedia",
			gestureTargetDashboards: "Apri {name}",
			gestureTargetCameras: "Mostra {name}",
			gestureTargetScripts: "Esegui {name}",
			gestureTargetAutomations: "Avvia {name}",
			gestureActionBack: "Indietro",
			gestureActionNextView: "Vista successiva",
			gestureActionPreviousView: "Vista precedente",
			gestureActionDefaultDashboard: "Plancia predefinita",
			gestureActionReload: "Ricarica la pagina",
			gestureActionSearch: "Ricerca rapida",
			gestureActionWake: "Riattiva lo schermo",
			gestureActionScreenOff: "Spegni lo schermo",
			gestureActionScreensaver: "Avvia o arresta il salvaschermo",
			gestureActionBrightnessUp: "Aumenta la luminosità",
			gestureActionBrightnessDown: "Riduci la luminosità",
			gestureActionNavbar: "Mostra la barra di navigazione",
			gestureActionSettings: "Apri le impostazioni del pannello",
			gestureActionLauncher: "Launcher delle app",
			gestureActionLock: "Blocca o sblocca la plancia",
			gestureActionGuide: "Mostra la guida ai gesti",
			gestureActionAssist: "Avvia Assist",
			gestureActionAssistStop: "Ferma Assist",
			gestureActionAreaLightsOff: "Spegni le luci in quest’area",
			gestureActionAreaLightsOn: "Accendi le luci in quest’area",
			gestureActionEvent: "Invia un evento del gesto",
			gestureActionPlayPause: "Riproduci o metti in pausa i contenuti multimediali del pannello"
		},
		entityFilter: /* @__PURE__ */ JSON.parse("{\"liveUnavailable\":\"Gli aggiornamenti in tempo reale non sono disponibili. I dati visualizzati potrebbero essere obsoleti. Ricarica per riconnetterti.\",\"prototype\":\"Development\",\"notice\":\"v1.1 development. Each manual choice is stored in the authoritative dashboard document immediately. Stored choices do not change panel entity filters. Earlier preview choices are not imported.\",\"about\":\"Informazioni sulle scelte salvate\",\"details\":\"Dettagli della dashboard\",\"title\":\"Filtro delle entità lato server\",\"dashboard\":\"Dashboard\",\"findings\":\"Riscontri dell’analisi\",\"findingsHelp\":\"«Segna come esaminato» registra l’esame di questo tipo di riscontro per questa vista. «Approva» salva nei dati della dashboard l’elenco finito delle entità corrispondenti al selettore. «Ripristina» cancella il contrassegno di esame e l’approvazione del selettore. I filtri delle entità sui pannelli restano invariati.\",\"noFindings\":\"L’analisi non ha prodotto riscontri. Questo non dimostra che il filtro copra tutte le entità i cui dati potrebbero essere letti da una dashboard.\",\"entities\":\"Entità\",\"search\":\"Cerca in questa pagina\",\"entityId\":\"ID entità\",\"addPin\":\"Fissa entità\",\"entitiesHelp\":\"Ogni cambio di modalità viene salvato subito. «Automatica» rimuove un’inclusione o un’esclusione manuale. «Fissata» salva un’inclusione e «Esclusa» salva un’esclusione. Seleziona più entità per modificarle in un’unica operazione. La selezione viene mantenuta quando cambi pagina. Puoi fissare l’ID di qualsiasi entità nota a Home Assistant, anche se non ha uno stato attuale. La ricerca filtra soltanto questa pagina.\",\"noEntities\":\"Nessuna entità corrispondente.\",\"previous\":\"Precedente\",\"next\":\"Successiva\",\"automatic\":\"Automatica\",\"pinned\":\"Fissata\",\"excluded\":\"Esclusa\",\"invalidEntity\":\"Inserisci un ID entità in minuscolo, come light.kitchen, lungo al massimo 255 caratteri.\",\"conflict\":\"Le scelte salvate sono cambiate altrove. Ricarica la dashboard prima di scegliere nuovamente un’azione.\",\"unknownDashboard\":\"Questa dashboard non è più disponibile. Ricarica l’elenco delle dashboard.\",\"confirmationRequired\":\"Per l’esclusione serve un’analisi aggiornata della dashboard. Se la dashboard fa riferimento all’entità, serve anche una conferma aggiornata dell’esclusione. Ricarica i dati prima di riprovare.\",\"unavailable\":\"L’analisi attuale della dashboard non è disponibile. Non è possibile salvare esclusioni né approvazioni dei selettori. Ricarica i dati per aggiornare le informazioni disponibili.\",\"invalidEdit\":\"Panel Assistant ha rifiutato di salvare questa scelta. Controllala e riprova.\",\"failed\":\"Panel Assistant non ha potuto completare la richiesta. Ricarica i dati prima di riprovare.\",\"excludeConfirm\":\"La dashboard salvata fa riferimento a {entity}. Salvare un’esclusione per questa entità? I filtri delle entità sui pannelli restano invariati.\",\"loading\":\"Caricamento dei dati salvati della dashboard…\",\"noDashboards\":\"Nessuna dashboard disponibile.\",\"saving\":\"Salvataggio della scelta…\",\"saved\":\"Scelta manuale salvata. I filtri delle entità sui pannelli sono invariati.\",\"configReference\":\"Riferimento nella dashboard\",\"candidate\":\"Candidata\",\"manual\":\"Scelta manuale salvata\",\"modeFor\":\"Modalità per {entity}\",\"page\":\"{first}–{last} di {total}\",\"summary\":\"Riferimenti nella dashboard: {static} · candidate: {candidates} · inclusioni salvate: {pins} · esclusioni salvate: {exclusions}\",\"analyzedAt\":\"Analisi: {time} · revisione {revision}\",\"notAnalyzed\":\"Questa dashboard non è ancora stata analizzata.\",\"findingSource\":\"Vista: {view} · {source}\",\"findingSize\":\"Dimensione: {size}\",\"findingLimit\":\"Dimensione: {size} · limite: {limit}\",\"reload\":\"Ricarica\",\"snapshotChanged\":\"I dati della dashboard sono cambiati durante il passaggio tra le pagine. Ricaricali prima di proseguire.\",\"staleIncarnation\":\"Questa dashboard è stata sostituita. Ricarica i dati prima di scegliere nuovamente un’azione.\",\"unknownEntity\":\"Home Assistant non conosce questo ID entità. Le modalità «Fissata» ed «Esclusa» richiedono uno stato attuale o una voce nel registro delle entità.\",\"storageError\":\"Panel Assistant non ha potuto confermare il salvataggio. Ricarica i dati per verificare le scelte salvate.\",\"unauthorized\":\"È necessario l’accesso come amministratore. Ricarica i dati dopo aver ripristinato l’accesso.\",\"observed\":\"Osservata\",\"refreshed\":\"Dati salvati della dashboard ricaricati. I filtri delle entità sui pannelli sono invariati.\",\"findingAcknowledge\":\"Segna come esaminato\",\"findingAccept\":\"Approva\",\"findingRestore\":\"Ripristina\",\"findingAcknowledged\":\"Esaminato\",\"findingAccepted\":\"Approvato\",\"findingStale\":\"Approvazione non più attuale\",\"findingAbsent\":\"Non più presente\",\"findingPending\":\"Nessuna decisione salvata\",\"findingAcceptConfirm\":\"Salvare l’approvazione delle entità corrispondenti a questo selettore ({size} in totale, {source})? L’operazione modifica i dati salvati della dashboard. I filtri delle entità sui pannelli restano invariati.\",\"findingSaved\":\"Decisione sul riscontro salvata. I filtri delle entità sui pannelli sono invariati.\",\"findingChanged\":\"Questo riscontro è cambiato o non è più disponibile. Ricarica i dati prima di scegliere nuovamente un’azione.\",\"findingNotAcceptable\":\"Non è possibile approvare questo riscontro. Ricarica i dati per consultare l’analisi attuale.\",\"findingConfirmationRequired\":\"Per l’approvazione servono un’analisi aggiornata della dashboard e una conferma corrispondente a tale analisi. Ricarica i dati prima di riprovare.\",\"retiredTitle\":\"Dashboard archiviate\",\"retiredLoad\":\"Carica il catalogo dei documenti archiviati\",\"retiredHelp\":\"Consulta le inclusioni delle entità fissate in passato. Se le importi, vengono aggiunte al documento attuale della stessa dashboard. Le esclusioni attuali hanno ancora la precedenza. Le esclusioni archiviate e le decisioni sui riscontri dell’analisi non vengono copiate. I filtri delle entità sui pannelli restano invariati.\",\"retiredEmpty\":\"Nessun documento archiviato.\",\"retiredInspect\":\"Consulta le inclusioni\",\"retiredAt\":\"Archiviato: {time} · istanza {incarnation}\",\"retiredCounts\":\"Inclusioni archiviate: {pins} · esclusioni archiviate: {exclusions}\",\"retiredNoPins\":\"Questo documento archiviato non contiene inclusioni di entità.\",\"retiredAdopt\":\"Importa inclusioni archiviate\",\"retiredTargetRequired\":\"Seleziona il documento attuale di questa dashboard per importarne le inclusioni archiviate.\",\"retiredConfirm\":\"Importare tutte le inclusioni archiviate di {dashboard} (istanza {incarnation}) nel documento attuale della dashboard ({pins} in totale)? Le esclusioni attuali hanno ancora la precedenza. Le esclusioni archiviate e le decisioni sui riscontri dell’analisi non vengono copiate. I filtri delle entità sui pannelli restano invariati.\",\"retiredSaved\":\"Inclusioni salvate: {added} · entità già fissate: {already} · entità ignorate per le esclusioni attuali: {skipped}. I filtri delle entità sui pannelli sono invariati.\",\"retiredNotFound\":\"Questo documento archiviato non è più disponibile. Ricarica i documenti archiviati.\",\"retirementPending\":\"L’archiviazione non è ancora conclusa. Per ora le inclusioni non si possono importare. Ricarica i dati ad archiviazione conclusa.\",\"retiredInvalid\":\"Impossibile convalidare questo documento archiviato. Le sue inclusioni non si possono importare.\",\"retiredAttribution\":\"Scelta precedente «{mode}» · {actor} · {time}\",\"activateExclusion\":\"Attiva esclusione\",\"inactiveLabel\":\"Esclusione inattiva · {reason} · {time}\",\"inactiveUnknown\":\"Esclusione inattiva · dettagli non disponibili\",\"inactivePanelConflict\":\"Conflitto con un pannello\",\"inactivePreviouslyServed\":\"Il pannello era già stato servito dal server\",\"inactiveUnverifiedImport\":\"Esclusione importata da verificare\",\"inactiveConfirm\":\"Attivare l’esclusione inattiva di {entity} in {dashboard}? Motivo precedente: {reason} · {time}. {impact} L’attivazione rimuove l’eventuale inclusione attuale di questa entità fissata. Viene salvata un’esclusione attiva. I filtri delle entità sui pannelli restano invariati.\",\"inactiveStaticImpact\":\"La configurazione attuale della dashboard fa riferimento a questa entità. L’attivazione esclude questo riferimento dai dati salvati della dashboard.\",\"inactiveSaved\":\"Esclusione attivata e salvata. I filtri delle entità sui pannelli sono invariati.\",\"inactiveChanged\":\"Questa esclusione inattiva è cambiata o non è più disponibile. Ricarica i dati prima di attivarla.\",\"inactiveConfirmationRequired\":\"Per l’attivazione servono la scelta di esclusione inattiva attuale e una conferma per la dashboard. Ricarica i dati prima di riprovare.\",\"inactiveCount\":\"Esclusioni inattive: {count}\",\"retiredRemove\":\"Rimuovi record archiviato\",\"retiredRemoveHelp\":\"Rimuove definitivamente questo record archiviato. La dashboard attuale e i filtri delle entità sui pannelli restano invariati.\",\"retiredRemoveConfirm\":\"Rimuovere definitivamente il record archiviato di {dashboard} (istanza {incarnation})? Verranno eliminati i dati di quel record sulle entità fissate, sulle esclusioni e sulle decisioni relative ai riscontri dell’analisi. L’operazione è irreversibile. La dashboard attuale e i filtri delle entità sui pannelli restano invariati.\",\"retiredRemoved\":\"Record archiviato rimosso.\",\"retiredRemovalMarker\":\"Rimozione in sospeso · {actor} · {time}\",\"retiredRemoveRetry\":\"Riprova la rimozione\",\"retiredRemovalPending\":\"La rimozione di questo record archiviato è in sospeso. Ricarica la vista, carica il catalogo e seleziona «Riprova la rimozione». Per ora non puoi consultare il record né importare le entità fissate che contiene.\",\"statusUnavailable\":\"Non disponibile\",\"documentTitle\":\"Titolo della dashboard: {title}\",\"documentKey\":\"Chiave della dashboard: {key}\",\"registrationStatus\":\"Registrazione: {status}\",\"registrationRegistered\":\"Registrata\",\"registrationMissing\":\"Mancante\",\"registrationReplaced\":\"Sostituita\",\"observedCount\":\"Osservazioni conservate: {count}\",\"clearObserved\":\"Cancella osservazioni apprese\",\"clearObservedConfirm\":\"Cancellare tutte le osservazioni apprese per {dashboard} ({count} in totale)? I dati diagnostici non elaborati e le scelte manuali vengono conservati. L’operazione è irreversibile. I filtri delle entità sui pannelli restano invariati.\",\"observedCleared\":\"Osservazioni apprese cancellate. I dati diagnostici non elaborati e le scelte manuali sono stati conservati. I filtri delle entità sui pannelli sono invariati.\",\"reportDay\":\"Giorno del report {day}\",\"lastChange\":\"Ultima modifica all’insieme di entità del documento: {time} · aggiunte: {added} · rimosse: {removed} · {reasons}\",\"discoveryTitle\":\"Come vengono trovate le entità\",\"discoveryHelp\":\"Panel Assistant trova in tre punti le entità utilizzate da questa dashboard. Ogni riga indica quando è stato trovato qualcosa l’ultima volta nel punto corrispondente.\",\"discoveryServer\":\"Configurazione della dashboard · Ultima lettura: {time}. Entità trovate: {count}. La configurazione viene letta al salvataggio della dashboard e almeno una volta all’ora.\",\"discoveryServerNever\":\"Configurazione della dashboard · Non ancora letta.\",\"discoveryPanel\":\"Segnalazioni dei pannelli · Entità segnalate: {count}. Ultima segnalazione: {time}. Entità aggiunte automaticamente al filtro perché necessarie a un pannello: {added}. Entità fuori dal filtro: {outside}.\",\"discoveryPanelNone\":\"Segnalazioni dei pannelli · Negli ultimi 30 giorni nessun pannello ha inviato segnalazioni per questa dashboard.\",\"discoveryBrowser\":\"Editor delle dashboard e browser · Entità osservate: {count}. Ultima osservazione: {time}. Di queste, entità fuori dal filtro: {outside}.\",\"discoveryBrowserNone\":\"Editor delle dashboard e browser · Nessun monitoraggio. Panel Assistant non aggiunge script alle pagine di Home Assistant, quindi non rileva entità mentre modifichi una dashboard. Il salvataggio della dashboard avvia la lettura della configurazione descritta sopra.\",\"lastChangeUnavailable\":\"Ultima modifica all’insieme di entità del documento: {status}\",\"coverageStatus\":\"Copertura: {status}\",\"coverageUnqualified\":\"Non confermata\",\"panelConvergence\":\"Convergenza sui pannelli: {status}\",\"bulkPin\":\"Fissa la selezione\",\"bulkAutomatic\":\"Imposta la selezione su automatico\",\"bulkExclude\":\"Escludi la selezione\",\"bulkSelectFirst\":\"Seleziona prima almeno un’entità.\",\"bulkInactive\":\"Entità selezionate con un’esclusione da attivare: {count}. Attiva ogni esclusione dalla relativa riga oppure deseleziona l’entità.\",\"bulkExcludeConfirmOne\":\"Salvare un’esclusione per {count} entità selezionata? I filtri delle entità sui pannelli restano invariati.\",\"bulkExcludeConfirmOther\":\"Salvare le esclusioni per {count} entità selezionate? I filtri delle entità sui pannelli restano invariati.\",\"bulkExcludeReferenced\":\"La dashboard salvata fa riferimento a {count} di queste entità.\",\"bulkSaved\":\"Modificate e salvate in un’unica operazione {changed} scelte manuali su {requested}. I filtri delle entità sui pannelli restano invariati.\",\"bulkSavedSkippedOne\":\"Modificate e salvate in un’unica operazione {changed} scelte manuali su {requested}. 1 riga è rimasta com’era perché Home Assistant non ha alcuna entità con quel nome. I filtri delle entità sui pannelli restano invariati.\",\"bulkSavedSkippedOther\":\"Modificate e salvate in un’unica operazione {changed} scelte manuali su {requested}. {skipped} righe sono rimaste com’erano perché Home Assistant non ha entità con quei nomi. I filtri delle entità sui pannelli restano invariati.\",\"selectedNone\":\"Nessuna entità selezionata\",\"selectedOne\":\"{count} entità selezionata\",\"selectedOther\":\"{count} entità selezionate\",\"selectPage\":\"Seleziona tutte le entità mostrate\",\"selectEntity\":\"Seleziona {entity}\",\"columnEntity\":\"Entità\",\"columnChanges\":\"Cambiamenti\",\"columnBytes\":\"Dati\",\"columnPeriod\":\"Ultima ora / ultime 24 ore\",\"columnReason\":\"Motivo\",\"columnLastRead\":\"Ultima lettura\",\"columnMode\":\"Modalità\",\"notRecorded\":\"Non registrato\",\"volumeNote\":\"Le colonne «Cambiamenti» e «Dati» usano il registratore di Home Assistant. Mostrano i cambiamenti di stato dell’entità registrati nell’ultima ora e nelle ultime 24 ore, oltre alle dimensioni dello stato e degli attributi contenuti in quei cambiamenti. Questi valori stimano ciò che riceve un pannello iscritto agli aggiornamenti dell’entità. Verde, ambra e rosso indicano rispettivamente il terzo inferiore, medio e superiore delle entità di questa dashboard. Ricarica per leggere valori più recenti. Home Assistant li calcola al massimo una volta ogni cinque minuti.\",\"volumeUnavailable\":\"I valori di «Cambiamenti» e «Dati» non sono mostrati perché il registratore di Home Assistant non è in esecuzione.\",\"lastReadReportDay\":\"Ultima lettura: {day}\"}"),
		profiles: /* @__PURE__ */ JSON.parse("{\"title\":\"Profili hardware\",\"note\":\"I profili condivisi aggiornano automaticamente i pannelli assegnati quando vengono salvati. I pannelli offline si aggiornano alla riconnessione. I profili forniti restano invariati; modificarne una copia per personalizzarli. Per ripristinare un pannello, usare la sezione «Migrazione e ripristino» qui sotto.\",\"about\":\"Informazioni sui profili hardware\",\"library\":\"Profili e cronologia delle revisioni\",\"librarySize\":\"YAML archiviato: {size}\",\"delete\":\"Elimina revisione\",\"deleteConfirm\":\"Eliminare definitivamente questa revisione di «{profile}» dalla libreria di Home Assistant? Le copie sui pannelli rimangono al loro posto. Un pannello potrebbe ancora aver bisogno della copia nella libreria per il ripristino.\",\"deleted\":\"Revisione eliminata dalla libreria.\",\"new\":\"Nuovo profilo\",\"fork\":\"Modifica una copia\",\"discard\":\"Scarta le modifiche\",\"yaml\":\"YAML del profilo (incolla YAML per importare)\",\"save\":\"Salva profilo\",\"target\":\"Pannello di destinazione\",\"inspect\":\"Aggiorna lo stato del pannello\",\"preview\":\"Convalida per il pannello\",\"deliver\":\"Invia al pannello\",\"panelProfiles\":\"Profili su questo pannello\",\"capture\":\"Copia la revisione del pannello nella libreria\",\"activate\":\"Attiva la revisione della libreria (riavvia l'app)\",\"chooseProfile\":\"Scegli un profilo o una revisione\",\"choosePanel\":\"Scegli un pannello\",\"stock\":\"Fornito\",\"custom\":\"Personalizzato\",\"offline\":\"offline\",\"stockHelp\":\"Le revisioni fornite restano invariate. Le modifiche vengono salvate in una revisione personalizzata.\",\"customHelp\":\"Modificare la revisione più recente aggiorna tutti i pannelli che la seguono. Il salvataggio conserva le revisioni precedenti che potrebbero servire a un pannello.\",\"unsaved\":\"Modifiche non salvate. «Verifica» le prova senza salvarle. Salvare un profilo condiviso aggiorna i pannelli che lo usano.\",\"keepDraft\":\"Salvare o scartare le modifiche prima di scegliere un altro profilo.\",\"forkHelp\":\"Modificare e salvare un profilo personalizzato indipendente. I pannelli che seguono l’originale mantengono il profilo attuale.\",\"failed\":\"Operazione non riuscita. Aggiorna e riprova.\",\"working\":\"Operazione in corso…\",\"saved\":\"Profilo salvato nella libreria.\",\"refreshed\":\"Stato del pannello aggiornato.\",\"validated\":\"Risultato della convalida ricevuto. Controlla i dettagli prima dell'invio.\",\"delivered\":\"Revisione inviata. Il profilo attuale del pannello è stato mantenuto.\",\"activationRequested\":\"Attivazione richiesta. Aggiorna lo stato dopo il riavvio dell'app per verificare la revisione attiva.\",\"refused\":\"Il pannello non ha completato questa operazione. Controlla i dettagli.\",\"activationState\":\"Stato di attivazione\",\"active\":\"Profilo attivo\",\"reportedProfile\":\"Profilo segnalato\",\"reload\":\"Ricarica libreria e assegnazioni\",\"profileType\":\"Tipo di pannello fornito\",\"chooseType\":\"Scegli un tipo di pannello\",\"assignType\":\"Usa profilo come predefinito condiviso del tipo\",\"clearType\":\"Rimuovi predefinita condivisa del tipo\",\"assignPanel\":\"Usa profilo per questo pannello\",\"clearPanel\":\"Rimuovi eccezione del pannello\",\"storedAssignments\":\"Assegnazioni salvate (l’eccezione del pannello ha precedenza)\",\"desired\":\"Profilo desiderato\",\"assignmentSaved\":\"Assegnazione salvata. I pannelli assegnati si aggiorneranno automaticamente.\",\"offlineDesired\":\"Pannello offline. L’assegnazione salvata viene conservata e applicata alla riconnessione. Il profilo in esecuzione non è ancora confermato.\",\"reconcile\":\"Trasferisci la revisione assegnata a questo pannello\",\"reconcileResult\":\"Risultati della consegna ricevuti. I pannelli assegnati si aggiornano anche automaticamente; verificare sotto lo stato di esecuzione confermato.\",\"migrate\":\"Copia inventario del pannello nella libreria\",\"migration\":\"Aggiorna ricevuta di copia\",\"migrationComplete\":\"Copia completa dell’inventario esportato.\",\"migrationIncomplete\":\"Copia incompleta. Le revisioni locali conservate e i riferimenti di recupero sono elencati sotto.\",\"migrationBound\":\"L’acquisizione conserva le revisioni originali e i riferimenti di ripristino. Impostazioni effettive identiche possono condividere un profilo gestito. Questa ricevuta non è un backup completo e non consente di rimuovere gli originali dal pannello.\",\"noMigration\":\"Nessuna ricevuta di copia dell’inventario per questo pannello.\",\"recovery\":\"Byte di recupero conservati\",\"chooseRecovery\":\"Scegli una versione\",\"recoveryHelp\":\"I byte di recupero vengono conservati separatamente dai profili utilizzabili della libreria. L’esportazione mantiene esattamente lo YAML conservato; non lo convalida, assegna o attiva.\",\"export\":\"Esporta YAML di recupero esatto\",\"exported\":\"YAML di recupero esatto esportato.\",\"storageLoading\":\"Caricamento archivio profili…\",\"storageReady\":\"L’archivio profili è scrivibile.\",\"storageReadOnly\":\"L’archivio dei profili è di sola lettura. Il salvataggio e le assegnazioni sono disattivati. Puoi ancora visualizzare e verificare i profili.\",\"storageUnreadable\":\"Impossibile leggere l’archivio profili. Le modifiche centrali sono disabilitate. I profili forniti visualizzati non rappresentano una libreria vuota e funzionante. Ricarica dopo aver ripristinato l’archivio.\",\"conflict\":\"La libreria è cambiata. La bozza è stata conservata e le assegnazioni aggiornate. Controlla lo stato attuale, poi ripeti esplicitamente l’azione desiderata.\",\"selection\":\"Selezione del pannello\",\"stateAssigned\":\"Revisione assegnata\",\"stateUnassigned\":\"Nessuna assegnazione\",\"stateAmbiguous\":\"L’assegnazione è ambigua: corrispondono più tipi di pannello o profili predefiniti. Controlla i tipi corrispondenti e i profili predefiniti condivisi; imposta un’eccezione esplicita per il pannello se necessario.\",\"statePending\":\"In attesa dell’aggiornamento automatico del profilo\",\"stateDelivered\":\"Revisione trasferita; attivazione invariata\",\"stateRefused\":\"Trasferimento rifiutato\",\"assignmentChanged\":\"Le assegnazioni sono cambiate durante il trasferimento. I trasferimenti completati sono conservati sotto. Le assegnazioni attuali sono state aggiornate; controllale prima di riprovare esplicitamente.\",\"validate\":\"Convalida\",\"validating\":\"Convalida YAML in corso…\",\"validationNeedsPanel\":\"Per la verifica serve un pannello connesso. Scegline uno in «Verifica su».\",\"valid\":\"Profilo valido.\",\"incompatible\":\"Il profilo non è compatibile; risolvi i problemi segnalati.\",\"invalidProfile\":\"Profilo non valido\",\"noIssues\":\"Nessun problema di convalida.\",\"notValidated\":\"Non ancora verificato. «Verifica» prova questo YAML sul pannello senza salvarlo.\",\"yamlChanged\":\"Il file YAML è cambiato. Verificalo prima di salvarlo.\",\"yamlChangedIssue\":\"Il file YAML è cambiato. Verificalo di nuovo per aggiornare l’elenco dei problemi.\",\"lineColumn\":\"riga {line}:{column}\",\"deliverSection\":\"Strumenti del pannello\",\"assignSection\":\"Revisione predefinita condivisa per il tipo\",\"assignHelp\":\"Usare un profilo condiviso per i pannelli che corrispondono allo stesso tipo fornito. Salvare le modifiche aggiorna automaticamente tutti i pannelli che seguono quel profilo.\",\"panelOverrideSection\":\"Usa un profilo diverso per un singolo pannello\",\"panelOverrideHelp\":\"Qualsiasi pannello può usare un profilo completo diverso. Scegliere la destinazione in Strumenti del pannello e impostarne l’eccezione. Rimuoverla ripristina il profilo predefinito condiviso del tipo.\",\"effectiveTypeDefault\":\"Origine effettiva: predefinita condivisa del tipo\",\"effectivePanelOverride\":\"Origine effettiva: eccezione del pannello\",\"effectiveUnassigned\":\"Origine effettiva: nessuna assegnazione\",\"effectiveAmbiguous\":\"Origine effettiva: tipi corrispondenti non risolti\",\"effectiveUnavailable\":\"Origine effettiva: non determinata di recente\",\"selectAuto\":\"Usa selezione automatica\",\"rollback\":\"Ripristina profilo\",\"selectAutoConfirm\":\"Usare la selezione automatica del profilo su {panel}? L’app del pannello potrebbe riavviarsi.\",\"rollbackConfirm\":\"Ripristinare l’ultimo profilo funzionante su {panel}? L’app del pannello potrebbe riavviarsi.\",\"automaticRecoveryUncertain\":\"Questo pannello non indica quale profilo verrà usato dalla selezione automatica. Il profilo predefinito di Panel Assistant può sostituire quello scelto dal pannello.\",\"centralRecoveryManaged\":\"Un’assegnazione centralizzata o le regole per il profilo predefinito possono avere la precedenza su questa azione di ripristino.\",\"recoverySection\":\"Migrazione e ripristino\",\"validationTitle\":\"Convalida\",\"comparedActive\":\"Confronto con il profilo attivo\",\"comparePending\":\"Verifica il file YAML attuale per confrontarlo con il profilo in uso.\",\"compareNoChanges\":\"Nessuna modifica semantica rispetto al profilo attivo.\",\"compareUnset\":\"(non impostato)\",\"saveFollowers\":\"Il salvataggio aggiorna automaticamente {count} pannelli che seguono questo profilo. I pannelli offline si aggiornano alla riconnessione.\",\"saveProfile\":\"Il salvataggio crea la revisione successiva di questo profilo condiviso. I pannelli che lo usano si aggiornano automaticamente.\",\"copyHelp\":\"Questa è una copia indipendente. I pannelli che seguono l’originale mantengono il profilo attuale.\",\"openProfileFirst\":\"Il profilo non è aperto nell’editor. Selezionalo di nuovo per inviarlo.\",\"saveNew\":\"Il salvataggio aggiunge un nuovo profilo personalizzato.\",\"sharedReplaced\":\"Qualcun altro ha modificato o eliminato questo profilo da quando l’hai aperto. Usa «Modifica una copia» per conservare le modifiche come nuovo profilo, oppure «Scarta le modifiche» per caricare la versione attuale.\",\"copyNeedsChange\":\"Questo YAML esiste già come profilo personalizzato. Modificare la copia prima di salvarla; i profili esistenti e i pannelli che li seguono rimangono invariati.\",\"revisionHistory\":\"Revisione precedente (sola lettura); modificarne una copia per usarla separatamente.\",\"followingSection\":\"Aggiornamenti automatici dei profili\",\"followingHelp\":\"I profili forniti seguono automaticamente gli aggiornamenti della distribuzione. I profili condivisi seguono le modifiche salvate. Qui sono elencati solo i pannelli in attesa o che richiedono attenzione.\",\"desiredRevision\":\"Revisione desiderata\",\"appliedRevision\":\"Revisione in esecuzione confermata\",\"stateOffline\":\"In attesa della riconnessione del pannello\",\"stateApplying\":\"Applicazione del profilo\",\"stateApplied\":\"Applicato\",\"stateRejected\":\"Profilo rifiutato; mantenuto l’ultimo profilo funzionante\",\"stateRolledBack\":\"Profilo ripristinato; mantenuto l’ultimo profilo funzionante\",\"stateUnsupported\":\"I profili automatici richiedono un aggiornamento dell’app del pannello\",\"stateError\":\"Aggiornamento del profilo non riuscito\",\"stateUnknown\":\"Non confermato\",\"noFollowers\":\"Nessun pannello disponibile.\",\"discoveryActive\":\"Le regole di rilevamento dei profili sono attive.\",\"discoveryPending\":\"Le regole di rilevamento dei profili sono in attesa di avvio.\",\"discoveryFailed\":\"Impossibile avviare alcune regole di rilevamento dei profili.\",\"discoverySection\":\"Rilevamento\",\"migrationGroups\":\"Impostazioni effettive identiche condividono un profilo. Le revisioni e le etichette originali rimangono nella ricevuta.\",\"sourceRevisions\":\"Revisioni originali\",\"savedFollowing\":\"Profilo salvato. I pannelli che lo seguono si aggiornano automaticamente.\",\"historical\":\"Revisione precedente\",\"editingShared\":\"Modifica del profilo condiviso\",\"fleetHelp\":\"Inizia dai profili segnalati dai tuoi pannelli e dalle loro assegnazioni salvate. Disattiva l’interruttore per esplorare il resto della libreria.\",\"fleetReading\":\"Lettura dei profili dai tuoi pannelli…\",\"fleetUnknown\":\"Non è stato possibile leggere alcuni pannelli. Il loro utilizzo attuale dei profili è sconosciuto.\",\"fleetEmpty\":\"Nessun profilo corrispondente della libreria è segnalato o assegnato. Disattiva l’interruttore per esplorare tutti i profili oppure copia una revisione del pannello nella libreria usando gli strumenti del pannello.\",\"fleetOnlyOnPanel\":\"Questa esatta revisione si trova solo sul pannello. Usa gli strumenti del pannello per copiarla nella libreria.\",\"fleetCount\":\"Pannelli che segnalano il profilo: {count}\",\"usageSection\":\"Dove viene usato questo profilo\",\"usageHelp\":\"I profili segnalati dai pannelli e le assegnazioni salvate sono mostrati separatamente. La sola corrispondenza hardware non significa che un profilo sia in uso.\",\"usageNone\":\"Nessun pannello ha segnalato questo profilo.\",\"usageFollowing\":\"Seguono questo profilo\",\"usageLastObserved\":\"Ultimo profilo osservato; utilizzo attuale non confermato\",\"updatesSummary\":\"Pannelli iscritti: {enrolled} su {total} · aggiornati: {current} · in attesa: {waiting} · richiedono attenzione: {attention}\",\"updateSource\":\"Origine aggiornamento\",\"sourceSupplied\":\"Profilo fornito automaticamente\",\"sourceType\":\"Predefinito condiviso per tipo\",\"sourcePanel\":\"Eccezione per pannello\",\"sourceAssigned\":\"Assegnazione salvata\",\"sourceNotEnrolled\":\"Non iscritto\",\"stateCurrent\":\"Aggiornato\",\"runningUnknown\":\"Profilo in esecuzione non confermato\",\"updateTarget\":\"Destinazione aggiornamento\",\"stateNotEnrolled\":\"Non iscritto\",\"effectiveSupplied\":\"Origine effettiva: profilo predefinito automatico fornito\",\"viewFleetOnly\":\"Solo i profili usati dai tuoi pannelli\",\"panelsSection\":\"I tuoi pannelli\",\"panelsHelp\":\"Ogni pannello usa automaticamente il profilo per il proprio hardware, a meno che tu non ne scelga un altro qui.\",\"panelsCount\":\"Pannelli: {count}\",\"panelsAttention\":\"Richiedono attenzione: {count}\",\"panelsOffline\":\"Offline: {count}\",\"columnPanel\":\"Pannello\",\"columnProfile\":\"Profilo\",\"columnState\":\"Stato\",\"profileFor\":\"Profilo per {panel}\",\"automatic\":\"Automatico\",\"automaticNamed\":\"Automatico · {profile}\",\"everyType\":\"{profile} · tutti i pannelli di tipo {type}\",\"stateUpToDate\":\"Aggiornato\",\"stateRunning\":\"In uso\",\"offlineShort\":\"Offline\",\"updatesOnReconnect\":\"Si aggiorna alla riconnessione\",\"keptLastWorking\":\"Ultimo profilo funzionante mantenuto\",\"sendAgain\":\"Invia di nuovo\",\"editSection\":\"Modifica un profilo\",\"profileMenu\":\"Profilo\",\"groupUsed\":\"Usati dai tuoi pannelli\",\"groupEarlier\":\"Versioni precedenti di {profile}\",\"groupCustom\":\"Altri profili personalizzati\",\"groupSupplied\":\"Altri profili forniti\",\"readOnlyVersion\":\"Versione {label} (sola lettura)\",\"usedBy\":\"In uso su {panels}.\",\"yamlLines\":\"YAML del profilo · righe: {count}\",\"openFull\":\"Apri la vista a schermo intero\",\"closeFull\":\"Chiudi la vista a schermo intero\",\"grip\":\"Trascina per mostrare più righe\",\"deleteVersion\":\"Elimina questa versione…\",\"checkSection\":\"Verifica su un pannello\",\"checkOn\":\"Verifica su\",\"check\":\"Verifica\",\"checkHelp\":\"Il pannello prova il profilo senza salvarlo né usarlo.\",\"sendSection\":\"Invia\",\"saveNothing\":\"Non c’è ancora nulla da salvare.\",\"tryOn\":\"Prova su {panel}\",\"tryOnHelp\":\"Fa passare {panel} a questo profilo. Gli altri pannelli mantengono il proprio. Puoi annullare questa modifica in «I tuoi pannelli».\",\"tryNeedsSave\":\"Salva prima il profilo.\",\"useForType\":\"Usa per tutti i pannelli di tipo {type}\",\"useForTypeHelp\":\"I pannelli con questo hardware che usano il profilo automatico passano a questo profilo. I pannelli con un profilo scelto manualmente mantengono quello assegnato.\",\"stopForType\":\"Smetti di usare per tutti i pannelli di tipo {type}\",\"stopForTypeHelp\":\"Questi pannelli tornano al loro profilo automatico.\",\"noType\":\"Apri un profilo per usarlo su tutti i pannelli con l’hardware corrispondente.\",\"toolsSub\":\"· profili installati su un pannello\",\"toolsPanel\":\"Pannello\",\"refresh\":\"Aggiorna\",\"installedNone\":\"Su questo pannello non ci sono profili in uso né profili che corrispondono al suo hardware.\",\"installedOffline\":\"{panel} è offline.\",\"installedReading\":\"Lettura dei dati di {panel}…\",\"chipRunning\":\"In uso\",\"chipSwitching\":\"Passaggio a questo profilo\",\"chipLastRunning\":\"In uso all’ultimo rilevamento\",\"chipLastSwitching\":\"Passaggio in corso all’ultimo rilevamento\",\"rowAuto\":\"scelto automaticamente per questo hardware\",\"rowPinned\":\"scelto per questo pannello\",\"rowMatches\":\"corrisponde a questo hardware\",\"copyToLibrary\":\"Copia nella libreria\",\"useThis\":\"Usa questo profilo\",\"matchedOn\":\"Corrispondenza per {predicates}\",\"matchPredicate\":\"{field}: {actual} (regola: {operator} «{value}»)\",\"matchProductName\":\"nome del prodotto\",\"matchModel\":\"modello\",\"matchDevice\":\"dispositivo\",\"matchEquals\":\"è uguale a\",\"matchStartsWith\":\"inizia con\",\"matchContains\":\"contiene\",\"panelFacts\":\"Questo pannello riporta il nome del prodotto {product}, il modello {model} e il dispositivo {device}. Questi dati servono a individuare i profili forniti che corrispondono.\",\"lastReply\":\"Ultima risposta del pannello\",\"recoveryTitle\":\"Ripristino\",\"recoverySub\":\"· quando il profilo di un pannello non funziona\",\"recoveryFor\":\"Per {panel} (selezionato in «Verifica su» e «Strumenti del pannello»). Ciascuna di queste azioni può riavviare l’app del pannello.\",\"goAutomatic\":\"Torna alla selezione automatica\",\"rollBackLast\":\"Ripristina l’ultimo profilo funzionante\",\"previousVersions\":\"Versioni precedenti\",\"openInEditor\":\"Apri nell’editor\",\"previousHelp\":\"Apre la versione in «Modifica un profilo» come nuovo profilo non salvato. Nulla cambia finché non lo salvi.\",\"openedCopy\":\"Aperto come nuovo profilo non salvato. Nulla cambia finché non lo salvi.\",\"runsProfile\":\"Usa {profile}\",\"lastRanProfile\":\"Profilo in uso all’ultimo rilevamento: {profile}\",\"rowSelected\":\"scelto per questo pannello, non ancora in uso\",\"chooseTypeHelp\":\"Scegli l’hardware a cui è destinato questo profilo personalizzato.\"}"),
		backups: {
			reclaimPending: "La pulizia dei backup del pannello è in attesa.",
			reclaimCompleted: "La pulizia dei backup del pannello è terminata.",
			reclaimRetained: "I file di backup locali sono stati conservati sul pannello.",
			reclaimFailed: "Non è stato possibile completare la pulizia dei backup del pannello.",
			reclaimBytes: "Liberati {size} sul pannello.",
			reclaimBusy: "Il pannello è occupato.",
			reclaimOffline: "Il pannello è offline.",
			reclaimUnsupported: "Questa versione dell’app del pannello non supporta la pulizia.",
			reclaimChanged: "Il backup locale è cambiato prima della pulizia.",
			reclaimLocalRecovery: "Il pannello ha ancora bisogno di una copia per il ripristino locale.",
			reclaimAmbiguous: "Non è stato possibile verificare il backup locale.",
			reclaimDeleteFailed: "Il pannello non ha potuto rimuovere il backup locale.",
			reclaimCentralUnavailable: "Non è stato possibile verificare la copia per il ripristino in Home Assistant.",
			reclaimExpired: "La richiesta di pulizia è scaduta.",
			reclaimReadOnly: "La memoria del pannello è in sola lettura.",
			reclaimTransferFailed: "Non è stato possibile copiare il backup locale in Home Assistant.",
			recoveryFiles: "File per il ripristino manuale",
			recoveryFilesHelp: "Scarica un file SQLite per il ripristino manuale.",
			backupPinned: "Questo backup è ancora necessario per la pulizia dei backup del pannello.",
			intro: "Panel Assistant conserva una copia delle impostazioni di ogni pannello ogni giorno, a ogni modifica e prima di ogni aggiornamento dell’app. Puoi riportare un pannello allo stato precedente oppure configurarne uno nuovo a partire dal backup del vecchio pannello.",
			loading: "Lettura dei backup…",
			loadFailed: "Impossibile leggere i backup.",
			noPanels: "Non è ancora stato aggiunto alcun pannello.",
			removed: "Rimosso",
			removedPanelName: "{panel} (rimosso)",
			lastBackup: "Ultimo backup: {time} · {reason}",
			noBackups: "Nessun backup per ora",
			automaticBackupsUnavailable: "I backup automatici richiedono che l’app del pannello sia connessa e possa eseguire backup senza approvazione. L’opzione «Esegui backup ora» può richiedere l’approvazione sul pannello.",
			whenBackedUp: "Il primo backup verrà creato al prossimo controllo giornaliero. Per crearlo subito, scegli «Esegui backup ora».",
			checkStored: "Ultimo controllo: {time} · Le impostazioni erano cambiate, quindi è stato conservato un backup.",
			checkUnchanged: "Ultimo controllo: {time} · Nessuna modifica.",
			checkFailed: "Ultimo controllo: {time} · Impossibile eseguire il backup del pannello.",
			notChecked: "Non ancora controllato",
			spaceUsed: "I backup del pannello occupano {size}.",
			removedNote: "Rimosso da Home Assistant il {removed}. I suoi backup verranno eliminati il {due}. Fino ad allora puoi usarne uno per ripristinare un nuovo pannello.",
			triggerScheduled: "Backup giornaliero",
			triggerChange: "Modifica delle impostazioni",
			triggerBeforeUpdate: "Prima di un aggiornamento dell’app",
			triggerBeforeRestore: "Prima di un ripristino",
			triggerManual: "Backup manuale",
			backupsOne: "1 backup conservato",
			backupsMany: "{count} backup conservati",
			appBuild: "Build {build} dell’app",
			backUpNow: "Esegui backup ora",
			backingUp: "Backup in corso…",
			backedUp: "Backup completato.",
			backUpFailed: "Impossibile eseguire il backup del pannello. Deve essere connesso a Home Assistant.",
			download: "Scarica",
			downloadFailed: "Impossibile scaricare il backup.",
			restore: "Ripristina…",
			delete: "Elimina",
			deleteConfirm: "Eliminare il backup del {time}? L’operazione è irreversibile.",
			deleted: "Backup eliminato.",
			deleteFailed: "Impossibile eliminare il backup.",
			notKept: "Il backup non è più disponibile.",
			fromAnother: "Ripristina da un altro pannello",
			fromAnotherHelp: "Se questo pannello ne sostituisce un altro, puoi configurarlo a partire dal backup del vecchio pannello.",
			chooseBackup: "Scegli un backup",
			restoreTitle: "Ripristinare {panel} dal suo backup del {time}?",
			restoreTitleOther: "Ripristinare {panel} dal backup di {source} del {time}?",
			previewing: "Richiesta a {panel} di un’anteprima delle modifiche che verrebbero applicate con questo backup…",
			previewNoSummary: "Il pannello non ha fornito un riepilogo delle modifiche.",
			previewSettings: "Impostazioni da ripristinare: {count}",
			previewProfiles: "Profili del pannello da ripristinare: {count}",
			previewWakeWords: "Parole di attivazione da ripristinare: {count}",
			previewCompanion: "Verrebbe ripristinata la sessione di accesso nell’app Home Assistant Companion.",
			previewSkipped: "Elementi ignorati perché non si applicano a questo pannello: {items}",
			previewRestart: "Il pannello si riavvierà per completare il ripristino.",
			previewStateUnavailable: "Non è stato possibile leggere parte dello stato salvato in questo backup. Questa parte rimarrà com’è.",
			restoreSafety: "Prima del ripristino, Panel Assistant esegue un backup dello stato attuale di {panel} per consentirti di tornare allo stato precedente.",
			restoreNow: "Ripristina ora",
			cancel: "Annulla",
			close: "Chiudi",
			restoring: "Backup di {panel} in corso, seguito dal ripristino…",
			restoreStarted: "{panel} sta ripristinando il backup.",
			restoreNotBackedUp: "Non è stato possibile eseguire il backup preliminare del pannello, quindi non è stato ripristinato nulla.",
			restoreRefused: "Il pannello non ha ripristinato il backup: {reason}",
			restoreFailed: "Impossibile avviare il ripristino. Non è stato modificato nulla.",
			notConnected: "Per eseguire il ripristino, il pannello deve essere connesso a Panel Assistant. Non è stato modificato nulla.",
			panelBusy: "Il pannello è occupato con un’altra operazione, come un aggiornamento. Non è stato modificato nulla. Riprova al termine dell’operazione.",
			previewFailed: "Il pannello non ha potuto mostrare un’anteprima del backup. Non è stato modificato nulla. Il pannello deve essere connesso a Home Assistant."
		},
		overview: {
			empty: "Non ci sono ancora pannelli collegati a Home Assistant.",
			summaryPanels: "{count} pannelli",
			summaryPanelsOne: "{count} pannello",
			summaryOnline: "{count} online",
			summaryAttention: "{count} richiedono attenzione",
			summaryAttentionOne: "{count} richiede attenzione",
			summaryRestarting: "{count} in riavvio",
			summaryOffline: "{count} offline",
			statusOnline: "Online",
			statusConnected: "Connesso",
			statusAttention: "Attenzione",
			statusOffline: "Offline",
			statusNotLoaded: "Non caricato",
			statusRestarting: "Riavvio in corso",
			status_another_home_assistant: "Accesso effettuato a un altro Home Assistant",
			status_cannot_reach_home_assistant: "Impossibile raggiungere Home Assistant",
			status_certificate_untrusted: "Il pannello non considera attendibile il certificato di Home Assistant",
			status_not_signed_in: "Accesso a Home Assistant non effettuato",
			restart_update: "Aggiornamento in corso · di nuovo disponibile tra circa un minuto",
			restart_settings: "Applicazione delle impostazioni · di nuovo disponibile a breve",
			restart_recovery: "Ripristino in corso · di nuovo disponibile a breve",
			restart_reboot: "Riavvio del sistema · di nuovo disponibile tra circa un minuto",
			repairOpen: "C’è una riparazione aperta per questo pannello",
			moreRepairs: "{text} (+{count} altre)",
			fix: "Risolvi",
			app: "App",
			update: "aggiornamento {version}",
			updateOpen: "Apri questo aggiornamento per installarlo",
			address: "Indirizzo",
			up: "Tempo di attività",
			lastSeen: "Ultimo contatto",
			ago: "{time} fa",
			cpu: "CPU",
			memory: "Memoria",
			soc: "SoC",
			wifi: "Wi-Fi",
			screen: "Schermo",
			brightness: "Luminosità",
			off: "spento",
			dashboard: "Dashboard",
			dashboardTitle: "Mostra la dashboard o la ricarica se è già visibile",
			identify: "Identifica",
			identifying: "Identificazione in corso…",
			view: "Visualizza e controlla",
			viewOnly: "Visualizza",
			reboot: "Riavvia",
			rebootNow: "Riavvia ora",
			cancel: "Annulla",
			failed: "Impossibile raggiungere {panel}. Non è stato modificato nulla.",
			whyOffline: "I comandi saranno di nuovo disponibili quando il pannello si riconnetterà.",
			whyRestarting: "I comandi saranno di nuovo disponibili quando il pannello tornerà operativo.",
			whyNoSession: "I comandi saranno di nuovo disponibili quando il pannello si connetterà a Panel Assistant.",
			refresh: "↻ Aggiorna",
			close: "Chiudi",
			back: "← Indietro",
			launcher: "Schermata Home",
			androidSettings: "Impostazioni Android",
			capturing: "Acquisizione della schermata in corso…",
			tapHint: "Fai clic sull’immagine per toccare lo schermo del pannello in quel punto.",
			viewOnlyHint: "Questo pannello può mostrare lo schermo, ma non accetta tocchi da remoto.",
			shotFailed: "Il pannello non ha inviato una schermata. Prova a selezionare «Aggiorna».",
			sendingTap: "Invio del tocco…",
			tapDone: "Tocco inviato. Schermata aggiornata.",
			tapUnknown: "L’esito del tocco è sconosciuto. Acquisizione della schermata in corso…",
			tapUnknownDone: "L’esito del tocco è sconosciuto. Questa è la schermata attuale del pannello.",
			sending: "Invio in corso…",
			sentShort: "Inviato.",
			sent: "Inviato. Acquisizione della schermata in corso…",
			sentDone: "Inviato. Schermata aggiornata.",
			commandFailed: "Il pannello non ha eseguito il comando. Non è stato modificato nulla."
		}
	},
	nl: {
		sidebar: {
			reportOpen: "Naar de ontwikkelaar sturen",
			reportDisclosure: "Als je het rapport verstuurt, deel je via een besloten ondersteuningsdienst gegevens over het paneel en eventuele beschikbare recente waarschuwingen van het paneel met de ontwikkelaar.",
			reportPreview: "Voorvertoning van het rapport",
			reportCopy: "Rapport kopiëren",
			reportReference: "Rapportreferentie",
			reportCopyReference: "Referentie kopiëren",
			reportClose: "Sluiten",
			reportSend: "Versturen",
			reportLoading: "Rapport wordt voorbereid…",
			reportSending: "Rapport wordt verstuurd…",
			reportSent: "Rapport verstuurd.",
			reportRefresh: "Het rapport is niet meer beschikbaar. Sluit dit venster en open het opnieuw om het rapport te vernieuwen.",
			reportLoadFailed: "Het rapport kon niet worden voorbereid. Sluit dit venster en open het opnieuw om het nogmaals te proberen.",
			reportSendFailed: "Het rapport kon niet worden verstuurd. Kies ‘Versturen’ om het opnieuw te proberen.",
			reportCopied: "Gekopieerd naar het klembord.",
			reportSelected: "De tekst is geselecteerd. Gebruik de kopieeropdracht van je apparaat.",
			title: "Panel Assistant",
			versionLabel: "{version} build {build}",
			menu: "Navigatie openen",
			choosePanel: "Paneel",
			more: "Meer opties",
			addPanel: "Paneel toevoegen",
			integrationSettings: "Integratie-instellingen",
			device: "Het Home Assistant-apparaat van dit paneel",
			showDevice: "Apparaat tonen",
			github: "GitHub",
			unreachable: "onbereikbaar",
			connectionDetails: "Verbindingsdetails",
			connectionPoll: "Laatste geslaagde statuscontrole: {time} ({age}).",
			connectionNoPoll: "Er is nog geen geslaagde statuscontrole vastgelegd.",
			connectionSessionUp: "Het paneel heeft een actieve sessie met Home Assistant.",
			connectionSessionDown: "Het paneel heeft geen actieve sessie met Home Assistant.",
			connectionAttempt: "Home Assistant probeerde {address} te bereiken: {outcome}.",
			connectionNoAttempt: "Voor het huidige adres is geen rechtstreekse statuscontrole vastgelegd.",
			connectionSeconds: "{count} sec. geleden",
			connectionMinutes: "{count} min. geleden",
			connectionHours: "{count} u. geleden",
			connectionDays: "{count} d. geleden",
			connectionTimeout: "de wachttijd voor de statuscontrole is verstreken",
			connectionRefused: "de verbinding is geweigerd",
			connectionTls: "de beveiligde verbinding is mislukt",
			connectionDns: "het adres kon niet worden opgezocht",
			connectionInvalid: "de statuscontrole kreeg een ongeldig antwoord",
			connectionIdentity: "de identiteit van het apparaat dat antwoordde, kwam niet overeen met die van dit paneel",
			connectionFailed: "de statuscontrole is mislukt",
			connectionAnswered: "het paneel heeft op de statuscontrole geantwoord",
			restarting: "Opnieuw starten ({reason})",
			restartingNext: "Dit paneel komt automatisch terug. Je hoeft de pagina niet te vernieuwen.",
			not_loaded: "niet geladen",
			opening: "{panel} openen…",
			loadingHint: "Een ogenblik",
			empty: "Er zijn nog geen panelen gekoppeld.",
			failed: "Het paneel kon niet worden geopend. Er wordt binnenkort opnieuw geprobeerd.",
			admin: "Een beheerder moet deze pagina openen.",
			unreachableBody: "Home Assistant kan dit paneel momenteel niet bereiken.",
			notLoadedBody: "Dit paneel is niet geladen in Home Assistant.",
			closed: "Dit paneel is gesloten.",
			frameTitle: "Paneelinterface",
			picklesStory: "Pickles de panda is ontsnapt en richt een ravage aan. Hij is traag en koppig, dus het kan even duren om hem terug te krijgen.",
			unreachableNext: "Controleer of het paneel aanstaat en is verbonden met je netwerk.",
			notLoadedNext: "Open Integratie-instellingen om de verbinding van dit paneel te controleren.",
			failedNext: "Wacht even terwijl we het opnieuw proberen, of kies een ander paneel.",
			closedNext: "Kies een ander paneel of wacht tot dit paneel opnieuw verbinding maakt.",
			pillOpening: "Openen",
			pillUnreachable: "Onbereikbaar",
			pillNotLoaded: "Niet geladen",
			pillRetrying: "Opnieuw proberen",
			pillClosed: "Gesloten"
		},
		updateIndicator: {
			updateStatus: "Updates voor Panel Assistant",
			updatePrereleaseOn: "Voorlopige versies zijn ingeschakeld.",
			updatePrereleaseOff: "Voorlopige versies zijn uitgeschakeld.",
			updatePrereleaseDisabled: "Open Voorlopige versie onder Uitgeschakelde entiteiten op de HACS-apparaatpagina. Zet in de instellingen van de entiteit Ingeschakeld aan en kies Bijwerken. Zet de schakelaar Voorlopige versie aan zodra deze verschijnt.",
			updatePrereleaseUnknown: "De status van voorlopige versies is niet beschikbaar.",
			updateOpenStore: "Winkelinstellingen openen",
			updateOpenHacsDevice: "HACS-apparaat openen",
			updateAvailable: "Panel Assistant {version} is beschikbaar",
			updateInstalling: "Panel Assistant {version} wordt geïnstalleerd…",
			updateCurrent: "Je hebt versie {version}.",
			updateNotes: "Opmerkingen bij deze versie",
			updateInstall: "Installeren…",
			updateRestartTitle: "Start Home Assistant opnieuw om de update te voltooien",
			updateRestartDetail: "{installed} is geïnstalleerd. {loaded} blijft draaien totdat Home Assistant opnieuw wordt gestart.",
			updateRestart: "Herstart…",
			updateRestartConfirm: "Home Assistant nu opnieuw starten? Tijdens het opnieuw starten is het niet beschikbaar.",
			updateRestartNow: "Herstart",
			updateCancel: "Annuleer",
			updateRestartFailed: "Home Assistant is niet opnieuw gestart: {error}"
		},
		haInstall: {
			title: "Panel Assistant op een paneel installeren",
			introduction: "Sluit het paneel met een USB-kabel aan op deze computer. Een nieuw venster zoekt het paneel en installeert de app.",
			release: "Versie",
			loading: "Versies laden…",
			catalogError: "De lijst met versies kon niet worden geladen.",
			empty: "Er zijn nog geen versies beschikbaar. Probeer het later opnieuw.",
			choose: "Aanbevolen versie",
			otherVersions: "Een andere versie kiezen",
			testing: "testversie",
			devBuild: "dev",
			retry: "Opnieuw proberen",
			start: "Doorgaan",
			cancel: "Annuleren",
			ready: "",
			unavailable: "Het installatieprogramma is niet beschikbaar. Werk Panel Assistant bij en probeer het opnieuw.",
			admin: "Vraag een Home Assistant-beheerder om panelen te installeren.",
			waiting: "Ga verder in het nieuwe venster.",
			preparing: "App voorbereiden…",
			downloading: "App voorbereiden…",
			verifying: "App voorbereiden…",
			verified: "Ga verder in het nieuwe venster.",
			installed: "Panel Assistant is geïnstalleerd. Rond het instellen van het paneel af in het venster dat je voor de installatie hebt geopend en sluit daarna dit tabblad.",
			cancelled: "Geannuleerd.",
			popup_blocked: "De browser heeft het nieuwe venster geblokkeerd. Sta pop-ups toe voor deze pagina en druk op Doorgaan.",
			invalid_request: "Kies eerst een versie.",
			failed: "Dat is niet gelukt. Druk op Doorgaan om het opnieuw te proberen."
		},
		installer: {
			title: "Je paneel instellen",
			preparing: "App voorbereiden…",
			preparingSlow: "De app wordt nog voorbereid. Houd het Home Assistant-tabblad open.",
			connectHeading: "Je paneel verbinden",
			connectBody: "Sluit het paneel met een USB-kabel aan op deze computer en druk op Mijn paneel zoeken.",
			usbDebugging: "USB-foutopsporing moet aan staan in de ontwikkelaarsopties van het paneel.",
			usbDebuggingHelp: "Zo zet je het aan",
			connect: "Mijn paneel zoeken",
			allowHeading: "Deze computer toestaan",
			allowBody: "Vink op het paneel ‘Altijd toestaan vanaf deze computer’ aan en tik op Toestaan, zodat Panel Assistant het later zonder kabel kan bijwerken.",
			checkingPanel: "Je paneel controleren…",
			confirmHeading: "Klaar om te installeren",
			confirmBody: "Hiermee installeer je de app en maak je die het startscherm van je paneel. Panel Assistant verwijdert je andere apps niet en schakelt ze niet uit.",
			install: "Installeren",
			restartedDifferentVersion: "Een eerdere installatiepoging gebruikte een andere versie. Die poging is terzijde gelegd.",
			alreadyInstalledHeading: "Al geïnstalleerd",
			alreadyInstalledBody: "Deze versie staat al op je paneel. Ga door om het instellen af te ronden; er wordt niets gekopieerd of opnieuw geïnstalleerd.",
			continueSetup: "Doorgaan",
			progressHeading: "Installeren",
			stepCopying: "App naar je paneel kopiëren…",
			stepFinishingCopy: "Kopiëren afronden…",
			stepInstalling: "Installeren…",
			stepStarting: "App starten…",
			stepPermissions: "De app geven wat die nodig heeft om te werken…",
			stepOpening: "Paneelconfiguratie openen…",
			stepWebView: "De browserengine van het paneel wordt bijgewerkt…",
			stepWebViewUpdated: "De browserengine van het paneel is up-to-date.",
			stepWebViewKept: "De browserengine van het paneel is ongewijzigd gelaten.",
			keepConnected: "Laat de kabel aangesloten totdat dit klaar is.",
			doneHeading: "Geïnstalleerd",
			doneOpening: "Je wordt naar de paneelconfiguratie geleid…",
			doneManual: "Rond het instellen af op het scherm van het paneel.",
			openSetup: "Paneelconfiguratie openen",
			errorHeading: "Dat is niet gelukt",
			tryAgain: "Opnieuw proberen",
			backToHa: "Terug naar Home Assistant",
			details: "Details voor ondersteuning",
			unsupported: "Deze browser kan niet communiceren met USB-apparaten. Open deze pagina in Chrome of Edge op een computer.",
			handoffFailure: "De app kon niet worden opgehaald uit Home Assistant. Ga terug naar Home Assistant en begin opnieuw.",
			noSelection: "Er is geen paneel gekozen. Druk op Mijn paneel zoeken en kies het in de lijst, of probeer een andere kabel: sommige kabels voeden het paneel zonder gegevens over te dragen.",
			connectionTimeout: "Het paneel antwoordde niet. Controleer of de kabel goed vastzit, of vervang die: een kabel kan het paneel voeden zonder gegevens over te dragen.",
			disconnected: "Het paneel is losgekoppeld. Sluit het weer aan, wacht tot het start en druk op Opnieuw proberen.",
			cancelled: "Geannuleerd.",
			pageClosed: "De pagina is gesloten.",
			progress: "Voortgang",
			installProgress: "Installatievoortgang",
			licenses: "Licenties van derden",
			doneAnotherHomeAssistant: "Dit paneel is aangemeld bij een andere Home Assistant. Wijzig op het paneel Home Assistant en meld je aan om het hier te verbinden.",
			reconnectedHeading: "Panel Assistant kan dit paneel weer bereiken",
			reconnectedBody: "Dit paneel heeft de app al, dus er is niets geïnstalleerd. Home Assistant kan het nu via je netwerk bijwerken."
		},
		errors: {
			installErrorGeneric: "Er ging iets mis. Laat het paneel aangesloten en druk op Opnieuw proberen.",
			installErrorUsbBusy: "Een andere app gebruikt de USB-verbinding. Sluit andere apps die de USB-verbinding van het paneel gebruiken en druk daarna op Opnieuw proberen.",
			installErrorBusy: "Het paneel is bezig met een andere installatie. Wacht een minuut en probeer het opnieuw.",
			installErrorStorage: "Deze browser kon de voortgang niet opslaan. Sta toe dat deze site gegevens opslaat en probeer het opnieuw.",
			installErrorTarget: "Er is een ander paneel aangesloten. Sluit hetzelfde paneel aan en probeer het opnieuw.",
			installErrorArtifact: "De app-download kon niet worden gecontroleerd. Ga terug naar Home Assistant en begin opnieuw.",
			installErrorNotClean: "De app staat al op dit paneel. Werk de app in plaats daarvan bij vanuit Home Assistant.",
			installErrorIncompatible: "Dit paneel kan deze versie van de app niet uitvoeren.",
			installErrorConnection: "De verbinding met het paneel is verbroken. Laat het aangesloten en druk op Opnieuw proberen.",
			installErrorHealth: "De app is geïnstalleerd, maar nog niet gestart. Wacht even en probeer het opnieuw.",
			installErrorPermissions: "De app is geïnstalleerd, maar de machtigingen konden niet worden bevestigd. Opnieuw proberen is veilig: laat het paneel aangesloten en druk op Opnieuw proberen."
		},
		journey: {
			version: "Versie",
			connect: "Verbinden",
			install: "Installeren",
			setup: "Instellen"
		},
		sidebarReason: {
			update: "update",
			settings: "instellingen",
			recovery: "herstel",
			reboot: "herstart"
		},
		support: {
			stopped: "Gestopt",
			cause: "Oorzaak",
			failedCheck: "Mislukte controle",
			error: "Fout",
			release: "Versie",
			panel: "Paneel",
			copied: "Gekopieerd",
			savedProgress: "Opgeslagen voortgang",
			earlierCopy: "Eerdere kopie",
			stagedCopy: "Klaargezette kopie",
			setAside: "Terzijde gelegd",
			alreadyInstalled: "Al geïnstalleerd",
			permissions: "Machtigingen",
			setupAddress: "Configuratieadres",
			setupHandover: "Configuratieoverdracht",
			displaySizing: "Weergave- en tekstgrootte",
			networkAdb: "ADB via netwerk",
			copiedDetail: "{bytes} bytes verstuurd; wachten op bevestiging van het paneel",
			none: "geen",
			setupMissing: "niet gevonden; instellen gaat verder op het paneel",
			webview: "WebView"
		},
		allPanels: {
			menu: "Menu",
			allPanels: "Alle panelen",
			panelsGroup: "Panelen",
			tabOverview: "Overzicht",
			tabSettings: "Instellingen",
			tabLogs: "Logboeken",
			logsCard: "Paneellogboeken",
			logsCardHelp: "Eén bestemming en één logniveau voor alle panelen, ook voor panelen die je later toevoegt. Als de bestemming op ‘Uit’ staat, worden live logregels alleen weergegeven zolang het tabblad ‘Logboeken’ open is.",
			logsHelp: "Over paneellogs",
			close: "Sluiten",
			descDestination: "Waar elk paneel zijn logs naartoe stuurt.",
			descHost: "Naam of adres van de Syslog-server, of de volledige HTTP-URL.",
			descPort: "Syslog-poort op die server.",
			descAlso: "Bewaar ook een kopie in Home Assistant.",
			descAppLevel: "Laagste ernstniveau van appberichten die worden verzonden.",
			descSystemLevel: "Laagste ernstniveau van Android-berichten die worden verzonden.",
			destination: "Bestemming",
			destinationOff: "Uit",
			destinationHomeAssistant: "Home Assistant-logboek",
			destinationUdp: "Syslog (UDP)",
			destinationTcp: "Syslog (TCP)",
			destinationHttp: "HTTP",
			destinationSaved: "{endpoint} ({protocol}), opgeslagen op {panel}",
			host: "Host of HTTP-URL",
			port: "Poort",
			alsoHomeAssistant: "Ook naar het Home Assistant-logboek schrijven",
			appLevel: "Logniveau van de app",
			systemLevel: "Logniveau van het systeem",
			levelOff: "Uit",
			levelVerbose: "Uitgebreid",
			levelDebug: "Foutopsporing",
			levelInfo: "Informatie",
			levelWarning: "Waarschuwing",
			levelError: "Fout",
			levelFatal: "Fataal",
			saving: "Opslaan…",
			saved: "Opgeslagen. Panelen die logboeken verzenden, maken opnieuw verbinding om de nieuwe instelling toe te passen.",
			errorHost: "Voer een host of HTTP-URL in.",
			errorSaved: "Die opgeslagen bestemming is niet meer beschikbaar. Kies een andere.",
			errorInvalid: "Controleer de host, URL en poort.",
			errorFailed: "Panel Assistant heeft de instelling niet opgeslagen. Probeer het opnieuw.",
			filterPanel: "Paneel",
			filterSource: "Bron",
			filterPriority: "Minimumniveau",
			sourceAll: "Alle bronnen",
			sourceApp: "App",
			sourceSystem: "Systeem",
			sourceConsole: "Browserconsole",
			logsOff: "Als de logbestemming op ‘Uit’ staat, worden live logregels alleen weergegeven zolang dit tabblad open is. Kies in ‘Instellingen’ een bestemming om de logregels te bewaren.",
			logsNotConnected: "{panel} is niet verbonden en verzendt nu dus geen logboeken.",
			logsNotOffered: "Op {panel} draait een app die zijn logboeken niet naar Panel Assistant verzendt.",
			openSettings: "Wijzigen in Instellingen",
			logsHint: "Regels die Panel Assistant sinds het starten van Home Assistant van elk paneel heeft ontvangen, nieuwste eerst, maximaal 500 per paneel. Ze worden niet opgeslagen.",
			logsEmpty: "Nog geen logregels. Nieuwe regels verschijnen hier zodra panelen ze verzenden.",
			tabEntities: "Entiteitsfilter",
			tabProfiles: "Profielen",
			tabBackups: "Back-ups",
			pause: "Pauzeren",
			resume: "Hervatten",
			clear: "Wissen",
			follow: "Nieuwe regels volgen",
			filterText: "Regels filteren",
			searchCard: "Panelen die andere apps kennen",
			searchLabel: "Zoek ze nadat Home Assistant is gestart",
			descSearch: "Eenmalig, 15 minuten nadat Home Assistant is gestart en alleen terwijl het inactief is, controleert Panel Assistant de apparaten die Fully Kiosk, Shelly, ESPHome en de Home Assistant Companion-app kennen en biedt de panelen daaronder aan bij Ontdekt. Er wordt geen contact gemaakt met adressen die al zijn toegevoegd. Bij het openen van Integratie toevoegen wordt er altijd naar gezocht.",
			searchSaved: "Opgeslagen.",
			descriptions: "Beschrijvingen",
			gesturesCard: "Gebaren",
			gestureAbout: "Over ‘{gesture}’",
			gestureNothing: "Niets",
			gestureAdd: "Gebaar toevoegen",
			gestureAddDesc: "Edges, two fingers, held corners and the wave. One-finger swipes and taps stay with the dashboard's cards. Fixed on every panel: bottom edge swipe up (navigation bar), seven taps top-left (unlock) and touch to wake.",
			gestureChoose: "Kiezen…",
			gestureRunsInHa: "Wordt in Home Assistant uitgevoerd met de naam en ruimte van dit paneel.",
			gestureHelpHa: "Home Assistant voert scripts, automatiseringen, ruimteacties en de gebaargebeurtenis uit met de naam van het paneel, de ruimte en het gebaar. Zo werkt dezelfde keuze in elke ruimte.",
			gestureDiffers: "Wijkt af",
			gestureDiffersLine: "{panel}: {action}.",
			gestureReset: "Terugzetten",
			gestureResetLabel: "‘{gesture}’ op {panel} terugzetten naar de waarde van ‘Alle panelen’",
			gestureSaved: "Opgeslagen. Verbonden panelen nemen de instelling direct over, de overige zodra ze weer verbinding maken.",
			gestureResetDone: "Teruggezet. Dit paneel volgt weer ‘Alle panelen’.",
			gestureErrorPanel: "Dit paneel is niet verbonden. De eigen instelling kan daarom nu niet worden teruggezet.",
			gestureErrorRefused: "Het paneel heeft zijn eigen instelling niet teruggezet. Probeer het opnieuw.",
			gestureTriggerEdgeTop: "Vanaf de bovenrand omlaag trekken",
			gestureDescEdgeTop: "Begin binnen 24 dp van de bovenrand en trek omlaag.",
			gestureTriggerEdgeLeft: "Vanaf de linkerrand naar binnen vegen",
			gestureDescEdgeLeft: "Veeg met één vinger vanaf de linkerrand.",
			gestureTriggerEdgeRight: "Vanaf de rechterrand naar binnen vegen",
			gestureDescEdgeRight: "Veeg met één vinger vanaf de rechterrand.",
			gestureTriggerTwoLeft: "Met twee vingers naar links vegen",
			gestureDescTwoLeft: "Overal op het dashboard.",
			gestureTriggerTwoRight: "Met twee vingers naar rechts vegen",
			gestureDescTwoRight: "Overal op het dashboard.",
			gestureTriggerTwoUp: "Met twee vingers omhoog vegen",
			gestureDescTwoUp: "Overal op het dashboard.",
			gestureTriggerTwoDown: "Met twee vingers omlaag vegen",
			gestureDescTwoDown: "Overal op het dashboard.",
			gestureTriggerTwoDoubleTap: "Met twee vingers dubbel tikken",
			gestureDescTwoDoubleTap: "Overal op het dashboard.",
			gestureTriggerHoldTopLeft: "Linkerbovenhoek ingedrukt houden",
			gestureDescHoldTopLeft: "Ongeveer één seconde. Door hier zeven keer snel te tikken ontgrendel je het dashboard nog steeds.",
			gestureTriggerHoldTopRight: "Rechterbovenhoek ingedrukt houden",
			gestureDescHoldTopRight: "Ongeveer één seconde.",
			gestureTriggerHoldBottomLeft: "Linkeronderhoek ingedrukt houden",
			gestureDescHoldBottomLeft: "Ongeveer één seconde.",
			gestureTriggerHoldBottomRight: "Rechteronderhoek ingedrukt houden",
			gestureDescHoldBottomRight: "Ongeveer één seconde.",
			gestureTriggerWave: "Zwaaien met het scherm uit",
			gestureDescWave: "Beweeg je hand over het paneel terwijl het scherm uitstaat. Alleen op panelen met een nabijheidssensor.",
			gestureGroupNavigation: "Navigatie",
			gestureGroupDashboards: "Dashboards",
			gestureGroupScreen: "Scherm",
			gestureGroupPanel: "Paneel",
			gestureGroupCameras: "Camera’s",
			gestureGroupAssist: "Assist",
			gestureGroupScripts: "Scripts",
			gestureGroupAutomations: "Automatiseringen",
			gestureGroupArea: "Ruimte van dit paneel",
			gestureGroupHomeAssistant: "Home Assistant",
			gestureGroupMedia: "Media",
			gestureTargetDashboards: "{name} openen",
			gestureTargetCameras: "{name} tonen",
			gestureTargetScripts: "{name} uitvoeren",
			gestureTargetAutomations: "{name} starten",
			gestureActionBack: "Terug",
			gestureActionNextView: "Volgende weergave",
			gestureActionPreviousView: "Vorige weergave",
			gestureActionDefaultDashboard: "Standaarddashboard",
			gestureActionReload: "Pagina herladen",
			gestureActionSearch: "Snel zoeken",
			gestureActionWake: "Scherm aanzetten",
			gestureActionScreenOff: "Scherm uitzetten",
			gestureActionScreensaver: "Schermbeveiliging starten of stoppen",
			gestureActionBrightnessUp: "Helderheid verhogen",
			gestureActionBrightnessDown: "Helderheid verlagen",
			gestureActionNavbar: "Navigatiebalk tonen",
			gestureActionSettings: "Paneelinstellingen openen",
			gestureActionLauncher: "Appstarter",
			gestureActionLock: "Dashboard vergrendelen of ontgrendelen",
			gestureActionGuide: "Gebarenhandleiding tonen",
			gestureActionAssist: "Assist starten",
			gestureActionAssistStop: "Assist stoppen",
			gestureActionAreaLightsOff: "Lichten in deze ruimte uit",
			gestureActionAreaLightsOn: "Lichten in deze ruimte aan",
			gestureActionEvent: "Gebaargebeurtenis versturen",
			gestureActionPlayPause: "Media op dit paneel afspelen of pauzeren"
		},
		entityFilter: /* @__PURE__ */ JSON.parse("{\"liveUnavailable\":\"Live-updates zijn niet beschikbaar. Getoonde gegevens kunnen verouderd zijn. Herlaad om opnieuw te verbinden.\",\"prototype\":\"Development\",\"notice\":\"v1.1 development. Each manual choice is stored in the authoritative dashboard document immediately. Stored choices do not change panel entity filters. Earlier preview choices are not imported.\",\"about\":\"Over opgeslagen keuzes\",\"details\":\"Dashboarddetails\",\"title\":\"Entiteitsfilter op de server\",\"dashboard\":\"Dashboard\",\"findings\":\"Analysebevindingen\",\"findingsHelp\":\"‘Als beoordeeld markeren’ legt vast dat je dit type bevinding voor deze weergave hebt beoordeeld. ‘Goedkeuren’ slaat de begrensde lijst met entiteiten die de selector oplevert op in de dashboardgegevens. ‘Herstellen’ verwijdert die beoordelingsmarkering en trekt de goedkeuring van deze selector in. De entiteitsfilters op de panelen blijven ongewijzigd.\",\"noFindings\":\"Deze analyse heeft geen bevindingen opgeleverd. Dat bewijst niet dat alle entiteiten die een dashboard kan uitlezen, zijn meegenomen.\",\"entities\":\"Entiteiten\",\"search\":\"Deze pagina doorzoeken\",\"entityId\":\"Entiteits-ID\",\"addPin\":\"Entiteit vastzetten\",\"entitiesHelp\":\"Elke wijziging van de modus wordt meteen opgeslagen. ‘Automatisch’ wist de keuze om een entiteit vast te zetten of uit te sluiten. Met ‘Vastgezet’ sla je de keuze op om de entiteit op te nemen. Met ‘Uitgesloten’ sla je de keuze op om de entiteit uit te sluiten. Vink entiteiten aan om er meerdere in één bewerking te wijzigen. De vinkjes blijven staan als je naar een andere pagina gaat. Je kunt elke bij Home Assistant bekende entiteits-ID vastzetten, ook als de entiteit geen actuele status heeft. Zoeken filtert alleen deze pagina.\",\"noEntities\":\"Geen overeenkomende entiteiten.\",\"previous\":\"Vorige\",\"next\":\"Volgende\",\"automatic\":\"Automatisch\",\"pinned\":\"Vastgezet\",\"excluded\":\"Uitgesloten\",\"invalidEntity\":\"Voer een entiteits-ID in kleine letters in, zoals light.kitchen, van maximaal 255 tekens.\",\"conflict\":\"De opgeslagen keuzes zijn elders gewijzigd. Laad het dashboard opnieuw voordat je weer een actie kiest.\",\"unknownDashboard\":\"Dit dashboard is niet meer beschikbaar. Laad de lijst met dashboards opnieuw.\",\"confirmationRequired\":\"Voor een uitsluiting is de actuele dashboardanalyse vereist. Als het dashboard naar de entiteit verwijst, is ook een actuele bevestiging van de uitsluiting vereist. Laad opnieuw voordat je het opnieuw probeert.\",\"unavailable\":\"De actuele dashboardanalyse is niet beschikbaar. Je kunt geen uitsluitingen of goedkeuringen voor selectors opslaan. Laad opnieuw om de beschikbare gegevens te vernieuwen.\",\"invalidEdit\":\"Panel Assistant heeft deze keuze voor opslag geweigerd. Controleer de keuze en probeer het opnieuw.\",\"failed\":\"Panel Assistant kon dit verzoek niet voltooien. Laad opnieuw voordat je het opnieuw probeert.\",\"excludeConfirm\":\"Het opgeslagen dashboard verwijst naar {entity}. Een uitsluiting opslaan voor deze entiteit? De entiteitsfilters op de panelen blijven ongewijzigd.\",\"loading\":\"Opgeslagen dashboardgegevens laden…\",\"noDashboards\":\"Er zijn geen dashboards beschikbaar.\",\"saving\":\"Keuze opslaan…\",\"saved\":\"Handmatige keuze opgeslagen. De entiteitsfilters op de panelen zijn ongewijzigd.\",\"configReference\":\"Dashboardverwijzing\",\"candidate\":\"Kandidaat\",\"manual\":\"Opgeslagen handmatige keuze\",\"modeFor\":\"Modus voor {entity}\",\"page\":\"{first}–{last} van {total}\",\"summary\":\"Dashboardverwijzingen: {static} · Kandidaten: {candidates} · Opgeslagen vastzettingen: {pins} · Opgeslagen uitsluitingen: {exclusions}\",\"analyzedAt\":\"Geanalyseerd op {time} · revisie {revision}\",\"notAnalyzed\":\"Dit dashboard is nog niet geanalyseerd.\",\"findingSource\":\"Weergave: {view} · {source}\",\"findingSize\":\"Aantal: {size}\",\"findingLimit\":\"Aantal: {size} · limiet: {limit}\",\"reload\":\"Opnieuw laden\",\"snapshotChanged\":\"De dashboardgegevens zijn gewijzigd tijdens het bladeren. Laad opnieuw voordat je verdergaat.\",\"staleIncarnation\":\"Dit dashboard is vervangen. Laad opnieuw voordat je weer een actie kiest.\",\"unknownEntity\":\"Home Assistant kent deze entiteits-ID niet. ‘Vastgezet’ en ‘Uitgesloten’ vereisen een actuele status of een vermelding in het entiteitenregister.\",\"storageError\":\"Panel Assistant kon de opslag niet bevestigen. Laad opnieuw om de opgeslagen keuzes te controleren.\",\"unauthorized\":\"Beheerderstoegang is vereist. Laad opnieuw zodra die toegang is hersteld.\",\"observed\":\"Waargenomen\",\"refreshed\":\"Opgeslagen dashboardgegevens opnieuw geladen. De entiteitsfilters op de panelen zijn ongewijzigd.\",\"findingAcknowledge\":\"Als beoordeeld markeren\",\"findingAccept\":\"Goedkeuren\",\"findingRestore\":\"Herstellen\",\"findingAcknowledged\":\"Beoordeeld\",\"findingAccepted\":\"Goedgekeurd\",\"findingStale\":\"Goedkeuring verouderd\",\"findingAbsent\":\"Niet meer aanwezig\",\"findingPending\":\"Geen beslissing opgeslagen\",\"findingAcceptConfirm\":\"Goedkeuring opslaan voor de entiteiten van deze selector ({size}, {source})? Hiermee wijzig je opgeslagen dashboardgegevens. De entiteitsfilters op de panelen blijven ongewijzigd.\",\"findingSaved\":\"Beslissing over de bevinding opgeslagen. De entiteitsfilters op de panelen zijn ongewijzigd.\",\"findingChanged\":\"Deze bevinding is gewijzigd of niet meer beschikbaar. Laad opnieuw voordat je weer een actie kiest.\",\"findingNotAcceptable\":\"Je kunt deze bevinding niet goedkeuren. Laad opnieuw om de actuele analyse te bekijken.\",\"findingConfirmationRequired\":\"Voor goedkeuring zijn de actuele dashboardanalyse en de bijbehorende actuele bevestiging vereist. Laad opnieuw voordat je het opnieuw probeert.\",\"retiredTitle\":\"Uit gebruik genomen dashboards\",\"retiredLoad\":\"Catalogus met uit gebruik genomen documenten laden\",\"retiredHelp\":\"Bekijk eerdere vastzettingen. Als je ze overneemt, worden ze toegevoegd aan het huidige document voor hetzelfde dashboard, waarbij huidige uitsluitingen voorrang houden. Gearchiveerde uitsluitingen en beslissingen over bevindingen worden niet gekopieerd. De entiteitsfilters op de panelen blijven ongewijzigd.\",\"retiredEmpty\":\"Geen uit gebruik genomen documenten.\",\"retiredInspect\":\"Vastzettingen bekijken\",\"retiredAt\":\"Uit gebruik genomen op {time} · exemplaar {incarnation}\",\"retiredCounts\":\"Gearchiveerde vastzettingen: {pins} · Gearchiveerde uitsluitingen: {exclusions}\",\"retiredNoPins\":\"Dit uit gebruik genomen document bevat geen vastzettingen.\",\"retiredAdopt\":\"Gearchiveerde vastzettingen overnemen\",\"retiredTargetRequired\":\"Selecteer het huidige document voor dit dashboard om de gearchiveerde vastzettingen over te nemen.\",\"retiredConfirm\":\"Alle gearchiveerde vastzettingen ({pins}) van {dashboard} ({incarnation}) overnemen in het huidige document? Huidige uitsluitingen houden voorrang. Gearchiveerde uitsluitingen en beslissingen over bevindingen worden niet gekopieerd. De entiteitsfilters op de panelen blijven ongewijzigd.\",\"retiredSaved\":\"Vastzettingen opgeslagen: {added}. Al vastgezet: {already}. Overgeslagen wegens huidige uitsluiting: {skipped}. De entiteitsfilters op de panelen zijn ongewijzigd.\",\"retiredNotFound\":\"Dit uit gebruik genomen document is niet meer beschikbaar. Laad de catalogus met uit gebruik genomen documenten opnieuw.\",\"retirementPending\":\"Het uit gebruik nemen is nog niet voltooid. Je kunt de vastzettingen nog niet overnemen. Laad opnieuw zodra het uit gebruik nemen is voltooid.\",\"retiredInvalid\":\"Dit uit gebruik genomen document kon niet worden gevalideerd. Je kunt de vastzettingen ervan niet overnemen.\",\"retiredAttribution\":\"Eerdere keuze: {mode} · {actor} · {time}\",\"activateExclusion\":\"Uitsluiting activeren\",\"inactiveLabel\":\"Inactieve uitsluiting · {reason} · {time}\",\"inactiveUnknown\":\"Inactieve uitsluiting · details niet beschikbaar\",\"inactivePanelConflict\":\"Conflict met paneel\",\"inactivePreviouslyServed\":\"Paneel werd eerder door de server bediend\",\"inactiveUnverifiedImport\":\"Geïmporteerde uitsluiting moet worden beoordeeld\",\"inactiveConfirm\":\"De inactieve uitsluiting voor {entity} op {dashboard} activeren? Oorspronkelijke reden: {reason} · {time}. {impact} Bij activering wordt een eventuele huidige vastzetting voor deze entiteit verwijderd. De uitsluiting wordt als actief opgeslagen. De entiteitsfilters op de panelen blijven ongewijzigd.\",\"inactiveStaticImpact\":\"De huidige dashboardconfiguratie verwijst naar deze entiteit. Door activering wordt die verwijzing uitgesloten van de opgeslagen dashboardgegevens.\",\"inactiveSaved\":\"Uitsluiting geactiveerd en opgeslagen. De entiteitsfilters op de panelen zijn ongewijzigd.\",\"inactiveChanged\":\"Deze inactieve uitsluiting is gewijzigd of niet meer beschikbaar. Laad opnieuw voordat je ze activeert.\",\"inactiveConfirmationRequired\":\"Voor activering zijn de actuele inactieve uitsluiting en de dashboardbevestiging vereist. Laad opnieuw voordat je het opnieuw probeert.\",\"inactiveCount\":\"Inactieve uitsluitingen: {count}\",\"retiredRemove\":\"Archiefrecord verwijderen\",\"retiredRemoveHelp\":\"Verwijder dit archiefrecord definitief. Het huidige dashboard en de entiteitsfilters op de panelen blijven ongewijzigd.\",\"retiredRemoveConfirm\":\"Het archiefrecord voor {dashboard} (exemplaar {incarnation}) definitief verwijderen? De in dit archiefrecord opgeslagen vastzettingen, uitsluitingen en keuzes bij analysebevindingen worden verwijderd. Je kunt dit niet ongedaan maken. Het huidige dashboard en de entiteitsfilters op de panelen blijven ongewijzigd.\",\"retiredRemoved\":\"Archiefrecord verwijderd.\",\"retiredRemovalMarker\":\"Verwijdering nog niet voltooid · {actor} · {time}\",\"retiredRemoveRetry\":\"Verwijderen opnieuw proberen\",\"retiredRemovalPending\":\"Het verwijderen van dit archiefrecord is nog niet voltooid. Laad de gegevens opnieuw, laad de catalogus en kies ‘Verwijderen opnieuw proberen’. Je kunt de vastzettingen niet bekijken of overnemen.\",\"statusUnavailable\":\"Niet beschikbaar\",\"documentTitle\":\"Dashboardtitel: {title}\",\"documentKey\":\"Dashboardsleutel: {key}\",\"registrationStatus\":\"Registratie: {status}\",\"registrationRegistered\":\"Geregistreerd\",\"registrationMissing\":\"Ontbreekt\",\"registrationReplaced\":\"Vervangen\",\"observedCount\":\"Bewaarde waarnemingen: {count}\",\"clearObserved\":\"Waarnemingen uit het leerproces wissen\",\"clearObservedConfirm\":\"Alle waarnemingen uit het leerproces voor {dashboard} wissen ({count})? Onbewerkte diagnostische gegevens en handmatige keuzes blijven bewaard. Je kunt dit niet ongedaan maken. De entiteitsfilters op de panelen blijven ongewijzigd.\",\"observedCleared\":\"Waarnemingen uit het leerproces gewist. Onbewerkte diagnostische gegevens en handmatige keuzes blijven bewaard. De entiteitsfilters op de panelen zijn ongewijzigd.\",\"reportDay\":\"Rapportagedag {day}\",\"lastChange\":\"Laatste wijziging van de entiteitenlijst in het document: {time} · {added} toegevoegd · {removed} verwijderd · {reasons}\",\"discoveryTitle\":\"Zo worden entiteiten gevonden\",\"discoveryHelp\":\"Panel Assistant vindt op drie plekken de entiteiten die dit dashboard gebruikt. Elke regel geeft aan wanneer er op die plek voor het laatst iets is gevonden.\",\"discoveryServer\":\"Dashboardconfiguratie · Laatst gelezen op {time}. Gevonden entiteiten: {count}. De configuratie wordt gelezen bij het opslaan van het dashboard en minstens één keer per uur.\",\"discoveryServerNever\":\"Dashboardconfiguratie · Nog niet gelezen.\",\"discoveryPanel\":\"Rapporten van panelen · Gerapporteerde entiteiten: {count}. Laatste rapport op {time}. Automatisch aan het filter toegevoegd omdat een paneel ze nodig had: {added}. Buiten het filter: {outside}.\",\"discoveryPanelNone\":\"Rapporten van panelen · In de afgelopen 30 dagen heeft geen enkel paneel een rapport over dit dashboard gestuurd.\",\"discoveryBrowser\":\"Dashboardeditor en browsers · Waargenomen entiteiten: {count}. Laatste waarneming op {time}. Daarvan buiten het filter: {outside}.\",\"discoveryBrowserNone\":\"Dashboardeditor en browsers · Worden niet gemonitord. Panel Assistant voegt geen script toe aan de pagina’s van Home Assistant en neemt daardoor geen entiteiten waar terwijl je een dashboard bewerkt. Bij het opslaan van het dashboard wordt de configuratie gelezen zoals hierboven beschreven.\",\"lastChangeUnavailable\":\"Laatste wijziging van de entiteitenlijst in het document: {status}\",\"coverageStatus\":\"Dekking: {status}\",\"coverageUnqualified\":\"Niet gekwalificeerd\",\"panelConvergence\":\"Convergentie van panelen: {status}\",\"bulkPin\":\"Geselecteerde entiteiten vastzetten\",\"bulkAutomatic\":\"Automatisch voor geselecteerde entiteiten\",\"bulkExclude\":\"Geselecteerde entiteiten uitsluiten\",\"bulkSelectFirst\":\"Selecteer eerst ten minste één entiteit.\",\"bulkInactive\":\"Bij {count} van de geselecteerde entiteiten wacht een uitsluiting op activering. Activeer elke uitsluiting in de bijbehorende rij of haal daar het vinkje weg.\",\"bulkExcludeConfirmOne\":\"Een uitsluiting opslaan voor {count} geselecteerde entiteit? De entiteitsfilters op de panelen blijven ongewijzigd.\",\"bulkExcludeConfirmOther\":\"Een uitsluiting opslaan voor {count} geselecteerde entiteiten? De entiteitsfilters op de panelen blijven ongewijzigd.\",\"bulkExcludeReferenced\":\"Het opgeslagen dashboard verwijst naar {count} hiervan.\",\"bulkSaved\":\"{changed} van de {requested} handmatige keuzes zijn gewijzigd en in één bewerking opgeslagen. De entiteitsfilters op de panelen zijn ongewijzigd.\",\"bulkSavedSkippedOne\":\"{changed} van de {requested} handmatige keuzes zijn gewijzigd en in één bewerking opgeslagen. 1 rij is ongewijzigd gebleven omdat Home Assistant geen entiteit met die naam kent. De entiteitsfilters op de panelen zijn ongewijzigd.\",\"bulkSavedSkippedOther\":\"{changed} van de {requested} handmatige keuzes zijn gewijzigd en in één bewerking opgeslagen. {skipped} rijen zijn ongewijzigd gebleven omdat Home Assistant geen entiteiten met die namen kent. De entiteitsfilters op de panelen zijn ongewijzigd.\",\"selectedNone\":\"Niets geselecteerd\",\"selectedOne\":\"{count} geselecteerd\",\"selectedOther\":\"{count} geselecteerd\",\"selectPage\":\"Alle getoonde entiteiten selecteren\",\"selectEntity\":\"{entity} selecteren\",\"columnEntity\":\"Entiteit\",\"columnChanges\":\"Wijzigingen\",\"columnBytes\":\"Data\",\"columnPeriod\":\"afgelopen uur / afgelopen dag\",\"columnReason\":\"Waarom in de lijst\",\"columnLastRead\":\"Laatst gelezen\",\"columnMode\":\"Modus\",\"notRecorded\":\"Niet vastgelegd\",\"volumeNote\":\"Wijzigingen en Data komen uit de recorder van Home Assistant. Het gaat om de statuswijzigingen die de recorder voor de entiteit heeft vastgelegd in het afgelopen uur en de afgelopen dag, en om de omvang van de bijbehorende status en attributen. De cijfers geven een schatting van wat een paneel ontvangt als het op de entiteit is geabonneerd. Groen, oranje en rood geven het laagste, middelste en hoogste derde van de entiteiten van dit dashboard aan. Bij herladen worden nieuwere cijfers opgehaald. Home Assistant berekent ze hoogstens één keer per vijf minuten.\",\"volumeUnavailable\":\"Er worden geen waarden getoond bij ‘Wijzigingen’ en ‘Data’, omdat de recorder van Home Assistant niet actief is.\",\"lastReadReportDay\":\"Laatst uitgelezen: {day}\"}"),
		profiles: /* @__PURE__ */ JSON.parse("{\"title\":\"Hardwareprofielen\",\"note\":\"Gedeelde profielen werken toegewezen panelen automatisch bij na het opslaan. Offline panelen worden bijgewerkt wanneer ze opnieuw verbinden. Meegeleverde profielen blijven ongewijzigd; bewerk een kopie om ze aan te passen. Gebruik het onderdeel ‘Migratie en herstel’ hieronder om een paneel te herstellen.\",\"about\":\"Over hardwareprofielen\",\"library\":\"Profielen en revisiegeschiedenis\",\"librarySize\":\"Opgeslagen YAML: {size}\",\"delete\":\"Revisie verwijderen\",\"deleteConfirm\":\"Deze revisie van ‘{profile}’ definitief verwijderen uit de bibliotheek van Home Assistant? Kopieën op panelen blijven behouden. Een paneel kan de kopie in de bibliotheek nog nodig hebben voor herstel.\",\"deleted\":\"Revisie verwijderd uit de bibliotheek.\",\"new\":\"Nieuw profiel\",\"fork\":\"Een kopie bewerken\",\"discard\":\"Wijzigingen verwerpen\",\"yaml\":\"Profiel-YAML (plak YAML om te importeren)\",\"save\":\"Profiel opslaan\",\"target\":\"Doelpaneel\",\"inspect\":\"Paneelstatus vernieuwen\",\"preview\":\"Valideren voor paneel\",\"deliver\":\"Naar paneel verzenden\",\"panelProfiles\":\"Profielen op dit paneel\",\"capture\":\"Paneelrevisie naar bibliotheek kopiëren\",\"activate\":\"Bibliotheekrevisie activeren (app herstarten)\",\"chooseProfile\":\"Kies een profiel of revisie\",\"choosePanel\":\"Kies een paneel\",\"stock\":\"Meegeleverd\",\"custom\":\"Aangepast\",\"offline\":\"offline\",\"stockHelp\":\"Meegeleverde revisies blijven ongewijzigd. Bij bewerken wordt een aangepaste revisie opgeslagen.\",\"customHelp\":\"Het bewerken van de nieuwste revisie werkt alle gekoppelde panelen bij. Bij het opslaan blijven eerdere revisies behouden die een paneel mogelijk nodig heeft.\",\"unsaved\":\"Niet-opgeslagen wijzigingen. Met ‘Controleren’ test je ze zonder op te slaan. Als je een gedeeld profiel opslaat, worden de gekoppelde panelen bijgewerkt.\",\"keepDraft\":\"Sla wijzigingen op of verwerp ze voordat u een ander profiel kiest.\",\"forkHelp\":\"Bewerk en bewaar een onafhankelijk aangepast profiel. Bestaande volgers behouden hun huidige profiel.\",\"failed\":\"De bewerking is mislukt. Vernieuw en probeer het opnieuw.\",\"working\":\"Bezig…\",\"saved\":\"Profiel opgeslagen in de bibliotheek.\",\"refreshed\":\"Paneelstatus vernieuwd.\",\"validated\":\"Validatieresultaat ontvangen. Controleer de details vóór het verzenden.\",\"delivered\":\"Revisie verzonden. Het huidige paneelprofiel is behouden.\",\"activationRequested\":\"Activering aangevraagd. Vernieuw de status nadat de app opnieuw is gestart om de actieve revisie te controleren.\",\"refused\":\"Het paneel heeft deze bewerking niet voltooid. Controleer de details.\",\"activationState\":\"Activeringsstatus\",\"active\":\"Actief profiel\",\"reportedProfile\":\"Gemeld profiel\",\"reload\":\"Bibliotheek en toewijzingen opnieuw laden\",\"profileType\":\"Meegeleverd paneeltype\",\"chooseType\":\"Kies een paneeltype\",\"assignType\":\"Profiel als gedeelde typestandaard gebruiken\",\"clearType\":\"Gedeelde standaard voor type wissen\",\"assignPanel\":\"Profiel voor dit paneel gebruiken\",\"clearPanel\":\"Paneeluitzondering wissen\",\"storedAssignments\":\"Opgeslagen toewijzingen (paneeluitzondering heeft voorrang)\",\"desired\":\"Gewenst profiel\",\"assignmentSaved\":\"Toewijzing opgeslagen. Toegewezen panelen worden automatisch bijgewerkt.\",\"offlineDesired\":\"Paneel offline. De opgeslagen toewijzing blijft behouden en wordt toegepast na opnieuw verbinden. Het actieve profiel is nog niet bevestigd.\",\"reconcile\":\"Toegewezen revisie naar dit paneel overdragen\",\"reconcileResult\":\"Overdrachtsresultaten ontvangen. Toegewezen panelen worden ook automatisch bijgewerkt; controleer hieronder de bevestigde actieve status.\",\"migrate\":\"Paneelinventaris naar bibliotheek kopiëren\",\"migration\":\"Kopieerbewijs vernieuwen\",\"migrationComplete\":\"Kopie van de geëxporteerde inventaris voltooid.\",\"migrationIncomplete\":\"Kopie onvolledig. Behouden lokale revisies en herstelverwijzingen staan hieronder.\",\"migrationBound\":\"De inventarisatie bewaart oorspronkelijke revisies en herstelverwijzingen. Gelijke effectieve instellingen kunnen één beheerd profiel delen. Dit bewijs is geen volledige back-up en staat het verwijderen van originelen op het paneel niet toe.\",\"noMigration\":\"Geen bewijs van inventariskopie voor dit paneel.\",\"recovery\":\"Bewaarde herstelbytes\",\"chooseRecovery\":\"Kies een versie\",\"recoveryHelp\":\"Herstelbytes worden apart van bruikbare bibliotheekprofielen bewaard. Exporteren behoudt de opgeslagen YAML exact; het valideert, wijst toe of activeert deze niet.\",\"export\":\"Exacte herstel-YAML exporteren\",\"exported\":\"Exacte herstel-YAML geëxporteerd.\",\"storageLoading\":\"Profielopslag laden…\",\"storageReady\":\"Profielopslag is beschrijfbaar.\",\"storageReadOnly\":\"Profielopslag is alleen-lezen. Je kunt profielen bekijken en controleren. Opslaan en toewijzen zijn uitgeschakeld.\",\"storageUnreadable\":\"Profielopslag kon niet worden gelezen. Centrale wijzigingen zijn uitgeschakeld. De getoonde meegeleverde profielen stellen geen lege, gezonde bibliotheek voor. Laad opnieuw nadat de opslag is hersteld.\",\"conflict\":\"De bibliotheek is gewijzigd. Je concept is behouden en toewijzingen zijn vernieuwd. Bekijk de huidige status en probeer je gewenste actie daarna expliciet opnieuw.\",\"selection\":\"Profielselectie op het paneel\",\"stateAssigned\":\"Revisie toegewezen\",\"stateUnassigned\":\"Geen toewijzing\",\"stateAmbiguous\":\"Toewijzing niet eenduidig: meerdere paneeltypen of gedeelde standaardtoewijzingen passen. Controleer welke. Stel zo nodig zelf een uitzondering in voor dit paneel.\",\"statePending\":\"Wachten op automatische profielupdate\",\"stateDelivered\":\"Revisie overgedragen; activering ongewijzigd\",\"stateRefused\":\"Overdracht geweigerd\",\"assignmentChanged\":\"Toewijzingen zijn tijdens de overdracht gewijzigd. Voltooide overdrachten blijven hieronder behouden. De huidige toewijzingen zijn vernieuwd; bekijk ze voordat je expliciet opnieuw probeert.\",\"validate\":\"Valideren\",\"validating\":\"YAML valideren…\",\"validationNeedsPanel\":\"Om te controleren heb je een verbonden paneel nodig. Kies er een bij ‘Controleren op’.\",\"valid\":\"Geldig profiel.\",\"incompatible\":\"Het profiel is niet compatibel; verhelp de gemelde problemen.\",\"invalidProfile\":\"Ongeldig profiel\",\"noIssues\":\"Geen validatieproblemen.\",\"notValidated\":\"Nog niet gecontroleerd. Met ‘Controleren’ test je deze YAML op het paneel zonder die op te slaan.\",\"yamlChanged\":\"De YAML is gewijzigd. Controleer die voordat je opslaat.\",\"yamlChangedIssue\":\"De YAML is gewijzigd. Controleer die om de lijst met problemen bij te werken.\",\"lineColumn\":\"regel {line}:{column}\",\"deliverSection\":\"Paneelhulpmiddelen\",\"assignSection\":\"Gedeelde standaard voor type\",\"assignHelp\":\"Gebruik één gedeeld profiel voor panelen die overeenkomen met hetzelfde meegeleverde type. Opgeslagen wijzigingen werken automatisch alle panelen bij die dat profiel volgen.\",\"panelOverrideSection\":\"Een ander profiel gebruiken voor één paneel\",\"panelOverrideHelp\":\"Elk paneel kan een ander volledig profiel gebruiken. Kies het doel onder Paneelhulpmiddelen en stel de uitzondering in. Wissen herstelt de gedeelde typestandaard.\",\"effectiveTypeDefault\":\"Effectieve bron: gedeelde standaard voor type\",\"effectivePanelOverride\":\"Effectieve bron: paneeluitzondering\",\"effectiveUnassigned\":\"Effectieve bron: geen toewijzing\",\"effectiveAmbiguous\":\"Effectieve bron: overeenkomende typen niet opgelost\",\"effectiveUnavailable\":\"Effectieve bron: niet opnieuw vastgesteld\",\"selectAuto\":\"Automatisch selecteren\",\"rollback\":\"Profiel terugzetten\",\"selectAutoConfirm\":\"Automatische profielselectie gebruiken op {panel}? De paneelapp kan opnieuw opstarten.\",\"rollbackConfirm\":\"Het laatst werkende profiel op {panel} terugzetten? De paneelapp kan opnieuw opstarten.\",\"automaticRecoveryUncertain\":\"Dit paneel meldt niet welk profiel de automatische selectie zal gebruiken. Het standaardprofiel van Panel Assistant kan het door het paneel gekozen profiel vervangen.\",\"centralRecoveryManaged\":\"Een centrale toewijzing of het beleid voor het standaardprofiel kan voorrang krijgen op deze herstelactie.\",\"recoverySection\":\"Migratie en herstel\",\"validationTitle\":\"Validatie\",\"comparedActive\":\"Vergelijking met actief profiel\",\"comparePending\":\"Controleer de huidige YAML om die met het actieve profiel te vergelijken.\",\"compareNoChanges\":\"Geen semantische wijzigingen ten opzichte van het actieve profiel.\",\"compareUnset\":\"(niet ingesteld)\",\"saveFollowers\":\"Opslaan werkt {count} gekoppelde panelen automatisch bij. Offline panelen worden bijgewerkt wanneer ze opnieuw verbinden.\",\"saveProfile\":\"Opslaan maakt de volgende revisie van dit gedeelde profiel. Panelen die het gebruiken worden automatisch bijgewerkt.\",\"copyHelp\":\"Dit is een onafhankelijke kopie. Bestaande volgers behouden hun huidige profiel.\",\"openProfileFirst\":\"Het profiel is niet geopend in de editor. Kies het opnieuw om het te verzenden.\",\"saveNew\":\"Bij het opslaan wordt een nieuw aangepast profiel toegevoegd.\",\"sharedReplaced\":\"Iemand anders heeft dit profiel gewijzigd of verwijderd sinds je het opende. Kies ‘Een kopie bewerken’ om je wijzigingen als nieuw profiel te bewaren, of ‘Wijzigingen verwerpen’ om de huidige versie te laden.\",\"copyNeedsChange\":\"Deze YAML bestaat al als aangepast profiel. Wijzig de kopie voordat u deze opslaat; bestaande profielen en de daaraan gekoppelde panelen blijven ongewijzigd.\",\"revisionHistory\":\"Eerdere revisie (alleen lezen); bewerk een kopie om deze apart te gebruiken.\",\"followingSection\":\"Automatische profielupdates\",\"followingHelp\":\"Meegeleverde profielen volgen automatisch updates van de distributie. Gedeelde profielen volgen opgeslagen wijzigingen. Hier staan alleen panelen die wachten of aandacht nodig hebben.\",\"desiredRevision\":\"Gewenste revisie\",\"appliedRevision\":\"Bevestigde actieve revisie\",\"stateOffline\":\"Wachten totdat het paneel opnieuw verbindt\",\"stateApplying\":\"Profiel wordt toegepast\",\"stateApplied\":\"Toegepast\",\"stateRejected\":\"Profiel geweigerd; laatste werkende profiel behouden\",\"stateRolledBack\":\"Profiel teruggedraaid; laatste werkende profiel behouden\",\"stateUnsupported\":\"Update van de paneelapp vereist voor automatische profielen\",\"stateError\":\"Profielupdate mislukt\",\"stateUnknown\":\"Niet bevestigd\",\"noFollowers\":\"Er zijn geen panelen beschikbaar.\",\"discoveryActive\":\"Regels voor profielherkenning zijn actief.\",\"discoveryPending\":\"Regels voor profielherkenning wachten op starten.\",\"discoveryFailed\":\"Sommige regels voor profielherkenning konden niet starten.\",\"discoverySection\":\"Apparaatdetectie\",\"migrationGroups\":\"Gelijke effectieve instellingen delen één profiel. Oorspronkelijke revisies en namen blijven in het bewijs bewaard.\",\"sourceRevisions\":\"Oorspronkelijke revisies\",\"savedFollowing\":\"Profiel opgeslagen. Gekoppelde panelen worden automatisch bijgewerkt.\",\"historical\":\"Eerdere revisie\",\"editingShared\":\"Gedeeld profiel bewerken\",\"fleetHelp\":\"Begin met de profielen die je panelen melden en hun opgeslagen toewijzingen. Zet de schakelaar uit om de rest van de bibliotheek te bekijken.\",\"fleetReading\":\"Profielen van je panelen lezen…\",\"fleetUnknown\":\"Sommige panelen konden niet worden uitgelezen. Hun huidige profielgebruik is onbekend.\",\"fleetEmpty\":\"Er zijn geen overeenkomende bibliotheekprofielen gemeld of toegewezen. Zet de schakelaar uit om alle profielen te bekijken of kopieer een paneelrevisie naar de bibliotheek met de paneeltools.\",\"fleetOnlyOnPanel\":\"Deze exacte revisie staat alleen op het paneel. Gebruik de paneeltools om deze naar de bibliotheek te kopiëren.\",\"fleetCount\":\"Meldende panelen: {count}\",\"usageSection\":\"Waar dit profiel wordt gebruikt\",\"usageHelp\":\"Profielen die panelen melden en opgeslagen toewijzingen worden apart weergegeven. Alleen overeenkomende hardware betekent niet dat een profiel wordt gebruikt.\",\"usageNone\":\"Geen panelen hebben dit profiel gemeld.\",\"usageFollowing\":\"Volgen dit profiel\",\"usageLastObserved\":\"Laatst waargenomen profiel; huidig gebruik is niet bevestigd\",\"updatesSummary\":\"Aangemelde panelen: {enrolled} van {total} · bijgewerkt: {current} · wachtend: {waiting} · aandacht nodig: {attention}\",\"updateSource\":\"Updatebron\",\"sourceSupplied\":\"Meegeleverd profiel automatisch\",\"sourceType\":\"Gedeelde standaard voor het type\",\"sourcePanel\":\"Afwijking per paneel\",\"sourceAssigned\":\"Opgeslagen toewijzing\",\"sourceNotEnrolled\":\"Niet aangemeld\",\"stateCurrent\":\"Bijgewerkt\",\"runningUnknown\":\"Actief profiel niet bevestigd\",\"updateTarget\":\"Updatedoel\",\"stateNotEnrolled\":\"Niet aangemeld\",\"effectiveSupplied\":\"Effectieve bron: meegeleverde automatische standaard\",\"viewFleetOnly\":\"Alleen profielen die je panelen gebruiken\",\"panelsSection\":\"Je panelen\",\"panelsHelp\":\"Een paneel gebruikt automatisch het profiel voor zijn hardware, tenzij je hier een ander profiel kiest.\",\"panelsCount\":\"Aantal panelen: {count}\",\"panelsAttention\":\"Aandacht nodig: {count}\",\"panelsOffline\":\"{count} offline\",\"columnPanel\":\"Paneel\",\"columnProfile\":\"Profiel\",\"columnState\":\"Status\",\"profileFor\":\"Profiel voor {panel}\",\"automatic\":\"Automatisch\",\"automaticNamed\":\"Automatisch · {profile}\",\"everyType\":\"{profile} · voor elk paneel van type {type}\",\"stateUpToDate\":\"Actueel\",\"stateRunning\":\"Actief\",\"offlineShort\":\"Offline\",\"updatesOnReconnect\":\"Wordt bijgewerkt zodra het paneel opnieuw verbinding maakt\",\"keptLastWorking\":\"Het laatst werkende profiel is behouden\",\"sendAgain\":\"Opnieuw verzenden\",\"editSection\":\"Een profiel bewerken\",\"profileMenu\":\"Profiel\",\"groupUsed\":\"In gebruik op je panelen\",\"groupEarlier\":\"Eerdere versies van {profile}\",\"groupCustom\":\"Andere aangepaste profielen\",\"groupSupplied\":\"Andere meegeleverde profielen\",\"readOnlyVersion\":\"Versie {label} (alleen-lezen)\",\"usedBy\":\"In gebruik op {panels}.\",\"yamlLines\":\"Profiel-YAML · aantal regels: {count}\",\"openFull\":\"Openen in volledig venster\",\"closeFull\":\"Volledig venster sluiten\",\"grip\":\"Sleep om meer regels te tonen\",\"deleteVersion\":\"Deze versie verwijderen…\",\"checkSection\":\"Controleren op een paneel\",\"checkOn\":\"Controleren op\",\"check\":\"Controleren\",\"checkHelp\":\"Het paneel test het profiel zonder het op te slaan of in gebruik te nemen.\",\"sendSection\":\"Verzenden\",\"saveNothing\":\"Nog niets om op te slaan.\",\"tryOn\":\"Uitproberen op {panel}\",\"tryOnHelp\":\"Schakelt {panel} over naar dit profiel. Andere panelen behouden hun profiel. Zet het profiel terug bij ‘Je panelen’.\",\"tryNeedsSave\":\"Sla eerst het profiel op.\",\"useForType\":\"Gebruiken voor alle panelen van type {type}\",\"useForTypeHelp\":\"Panelen met deze hardware die hun automatische profiel gebruiken, schakelen over naar dit profiel. Panelen waarvoor je een profiel hebt gekozen, behouden hun profiel.\",\"stopForType\":\"Niet meer gebruiken voor panelen van type {type}\",\"stopForTypeHelp\":\"Die panelen gebruiken weer hun automatische profiel.\",\"noType\":\"Open een profiel om het te gebruiken voor alle panelen met de bijbehorende hardware.\",\"toolsSub\":\"· wat er op één paneel is geïnstalleerd\",\"toolsPanel\":\"Paneel\",\"refresh\":\"Vernieuwen\",\"installedNone\":\"Geen enkel profiel op dit paneel is actief of komt overeen met de hardware.\",\"installedOffline\":\"{panel} is offline.\",\"installedReading\":\"{panel} wordt uitgelezen…\",\"chipRunning\":\"Actief\",\"chipSwitching\":\"Bezig met overschakelen\",\"chipLastRunning\":\"Laatst als actief gemeld\",\"chipLastSwitching\":\"Laatst gemeld: bezig met overschakelen\",\"rowAuto\":\"automatisch gekozen voor deze hardware\",\"rowPinned\":\"gekozen voor dit paneel\",\"rowMatches\":\"komt overeen met deze hardware\",\"copyToLibrary\":\"Naar bibliotheek kopiëren\",\"useThis\":\"Dit profiel gebruiken\",\"matchedOn\":\"Overeenkomst op basis van: {predicates}\",\"matchPredicate\":\"{field}: {actual} (regel: {operator} ‘{value}’)\",\"matchProductName\":\"productnaam\",\"matchModel\":\"model\",\"matchDevice\":\"apparaat\",\"matchEquals\":\"is gelijk aan\",\"matchStartsWith\":\"begint met\",\"matchContains\":\"bevat\",\"panelFacts\":\"Dit paneel meldt productnaam {product}, model {model} en apparaat {device}. Deze gegevens bepalen welke meegeleverde profielen overeenkomen.\",\"lastReply\":\"Laatste antwoord van het paneel\",\"recoveryTitle\":\"Herstel\",\"recoverySub\":\"· bij problemen met het profiel van een paneel\",\"recoveryFor\":\"Voor {panel} (gekozen bij ‘Controleren op’ en ‘Paneelhulpmiddelen’). Bij elke actie kan de paneelapp opnieuw opstarten.\",\"goAutomatic\":\"Terug naar automatische selectie\",\"rollBackLast\":\"Laatst werkende profiel terugzetten\",\"previousVersions\":\"Eerdere versies\",\"openInEditor\":\"Openen in editor\",\"previousHelp\":\"Opent de versie bij ‘Een profiel bewerken’ als een nieuw, niet-opgeslagen profiel. Er verandert niets totdat je het opslaat.\",\"openedCopy\":\"Geopend als een nieuw, niet-opgeslagen profiel. Er verandert niets totdat je het opslaat.\",\"runsProfile\":\"Actief op het paneel: {profile}\",\"lastRanProfile\":\"Laatst als actief gemeld: {profile}\",\"rowSelected\":\"gekozen voor dit paneel, nog niet actief\",\"chooseTypeHelp\":\"Kies de hardware waarvoor dit aangepaste profiel bedoeld is.\"}"),
		backups: {
			reclaimPending: "Het opruimen van back-ups op het paneel staat nog open.",
			reclaimCompleted: "Het opruimen van back-ups op het paneel is afgerond.",
			reclaimRetained: "Lokale back-upbestanden zijn op het paneel bewaard.",
			reclaimFailed: "Het opruimen van back-ups op het paneel kon niet worden voltooid.",
			reclaimBytes: "Er is {size} vrijgemaakt op het paneel.",
			reclaimBusy: "Het paneel is bezig.",
			reclaimOffline: "Het paneel is offline.",
			reclaimUnsupported: "Deze versie van de paneelapp ondersteunt opruimen niet.",
			reclaimChanged: "De lokale back-up is vóór het opruimen gewijzigd.",
			reclaimLocalRecovery: "Het paneel heeft nog een lokale herstelkopie nodig.",
			reclaimAmbiguous: "De lokale back-up kon niet worden geverifieerd.",
			reclaimDeleteFailed: "Het paneel kon de lokale back-up niet verwijderen.",
			reclaimCentralUnavailable: "De herstelkopie in Home Assistant kon niet worden geverifieerd.",
			reclaimExpired: "Het verzoek om op te ruimen is verlopen.",
			reclaimReadOnly: "De opslag van het paneel is alleen-lezen.",
			reclaimTransferFailed: "De lokale back-up kon niet naar Home Assistant worden gekopieerd.",
			recoveryFiles: "Bestanden voor handmatig herstel",
			recoveryFilesHelp: "Download een SQLite-bestand voor handmatig herstel.",
			backupPinned: "Deze back-up is nog nodig om back-ups op het paneel op te ruimen.",
			intro: "Panel Assistant bewaart een kopie van de instellingen van elk paneel. Dat gebeurt dagelijks, bij elke wijziging van de instellingen en vóór elke app-update. Met herstellen breng je een paneel terug naar een eerdere staat. Een nieuw paneel kan beginnen met een back-up van een oud paneel.",
			loading: "Back-ups laden…",
			loadFailed: "De back-ups konden niet worden geladen.",
			noPanels: "Er zijn nog geen panelen toegevoegd.",
			removed: "Verwijderd",
			removedPanelName: "{panel} (verwijderd)",
			lastBackup: "Laatste back-up {time} · {reason}",
			noBackups: "Nog geen back-ups",
			automaticBackupsUnavailable: "Automatische back-ups vereisen een verbonden paneelapp die zonder goedkeuring back-ups kan maken. Bij ‘Nu back-up maken’ kan om goedkeuring op het paneel worden gevraagd.",
			whenBackedUp: "De eerste back-up wordt gemaakt bij de volgende dagelijkse controle. Kies ‘Nu back-up maken’ om die meteen te maken.",
			checkStored: "Laatste controle {time}: de instellingen waren gewijzigd, dus er is een back-up bewaard",
			checkUnchanged: "Laatste controle {time}: er was niets gewijzigd",
			checkFailed: "Laatste controle {time}: er kon geen back-up van het paneel worden gemaakt",
			notChecked: "Nog niet gecontroleerd",
			spaceUsed: "De back-ups van dit paneel nemen {size} in",
			removedNote: "Op {removed} verwijderd uit Home Assistant. De back-ups van dit paneel worden op {due} verwijderd. Tot dan kun je met een van deze back-ups een nieuw paneel herstellen.",
			triggerScheduled: "Dagelijkse back-up",
			triggerChange: "Instellingen gewijzigd",
			triggerBeforeUpdate: "Vóór een app-update",
			triggerBeforeRestore: "Vóór een herstel",
			triggerManual: "Back-up op verzoek",
			backupsOne: "1 back-up bewaard",
			backupsMany: "{count} back-ups bewaard",
			appBuild: "app-build {build}",
			backUpNow: "Nu back-up maken",
			backingUp: "Back-up maken…",
			backedUp: "Back-up gemaakt.",
			backUpFailed: "Er kon geen back-up van het paneel worden gemaakt. Het paneel moet verbonden zijn met Home Assistant.",
			download: "Downloaden",
			downloadFailed: "De back-up kon niet worden gedownload.",
			restore: "Herstellen…",
			delete: "Verwijderen",
			deleteConfirm: "De back-up van {time} verwijderen? Dit kan niet ongedaan worden gemaakt.",
			deleted: "Back-up verwijderd.",
			deleteFailed: "De back-up kon niet worden verwijderd.",
			notKept: "Deze back-up is niet meer beschikbaar.",
			fromAnother: "Herstellen vanuit de back-up van een ander paneel",
			fromAnotherHelp: "Vervang je een paneel? Begin dan met een back-up van het oude paneel.",
			chooseBackup: "Kies een back-up",
			restoreTitle: "{panel} herstellen met zijn back-up van {time}?",
			restoreTitleOther: "{panel} herstellen met de back-up van {source} van {time}?",
			previewing: "Aan {panel} wordt gevraagd wat deze back-up zou wijzigen…",
			previewNoSummary: "Het paneel heeft geen overzicht gegeven van wat er zou veranderen.",
			previewSettings: "Te herstellen instellingen: {count}",
			previewProfiles: "Te herstellen paneelprofielen: {count}",
			previewWakeWords: "Te herstellen activeringswoorden: {count}",
			previewCompanion: "De aanmeldsessie in de Home Assistant Companion-app zou worden hersteld.",
			previewSkipped: "Overgeslagen omdat ze niet van toepassing zijn op dit paneel: {items}",
			previewRestart: "Het paneel start opnieuw op om het herstel te voltooien.",
			previewStateUnavailable: "Een deel van de opgeslagen gegevens kon niet uit deze back-up worden gelezen. Die gegevens blijven op het paneel zoals ze zijn.",
			restoreSafety: "Vóór het herstel bewaart Panel Assistant een back-up van de huidige staat van {panel}, zodat je het herstel ongedaan kunt maken.",
			restoreNow: "Nu herstellen",
			cancel: "Annuleren",
			close: "Sluiten",
			restoring: "Back-up van {panel} maken en daarna herstellen…",
			restoreStarted: "{panel} zet de back-up nu terug.",
			restoreNotBackedUp: "Er kon vooraf geen back-up van het paneel worden gemaakt. Er is niets hersteld.",
			restoreRefused: "Het paneel heeft de back-up niet teruggezet: {reason}",
			restoreFailed: "Het herstel kon niet worden gestart. Er is niets gewijzigd.",
			notConnected: "Het paneel moet met Panel Assistant verbonden zijn om te herstellen. Er is niets gewijzigd.",
			panelBusy: "Het paneel voert een andere bewerking uit, bijvoorbeeld een update. Er is niets gewijzigd. Probeer het opnieuw zodra die bewerking is voltooid.",
			previewFailed: "Het paneel kon geen voorbeeld van het herstel tonen. Er is niets gewijzigd. Het paneel moet verbonden zijn met Home Assistant."
		},
		overview: {
			empty: "Er zijn nog geen panelen gekoppeld aan Home Assistant.",
			summaryPanels: "{count} panelen",
			summaryPanelsOne: "{count} paneel",
			summaryOnline: "{count} online",
			summaryAttention: "{count} hebben aandacht nodig",
			summaryAttentionOne: "{count} heeft aandacht nodig",
			summaryRestarting: "{count} starten opnieuw op",
			summaryOffline: "{count} offline",
			statusOnline: "Online",
			statusConnected: "Verbonden",
			statusAttention: "Aandacht nodig",
			statusOffline: "Offline",
			statusNotLoaded: "Niet geladen",
			statusRestarting: "Wordt opnieuw gestart",
			status_another_home_assistant: "Aangemeld bij een andere Home Assistant",
			status_cannot_reach_home_assistant: "Kan Home Assistant niet bereiken",
			status_certificate_untrusted: "Vertrouwt het certificaat van Home Assistant niet",
			status_not_signed_in: "Niet aangemeld bij Home Assistant",
			restart_update: "Wordt bijgewerkt · over ongeveer een minuut weer beschikbaar",
			restart_settings: "Instellingen worden toegepast · zo weer beschikbaar",
			restart_recovery: "Wordt hersteld · zo weer beschikbaar",
			restart_reboot: "Wordt opnieuw gestart · over ongeveer een minuut weer beschikbaar",
			repairOpen: "In Reparaties staat een melding open voor dit paneel",
			moreRepairs: "{text} (+{count} meer)",
			fix: "Oplossen",
			app: "App",
			update: "update {version}",
			updateOpen: "Open deze update om die te installeren",
			address: "Adres",
			up: "Bedrijfsduur",
			lastSeen: "Laatst gezien",
			ago: "{time} geleden",
			cpu: "CPU",
			memory: "Geheugen",
			soc: "SoC",
			wifi: "Wi-Fi",
			screen: "Scherm",
			brightness: "Helderheid",
			off: "uit",
			dashboard: "Dashboard",
			dashboardTitle: "Toont het dashboard of laadt het opnieuw als het al wordt weergegeven",
			identify: "Identificeren",
			identifying: "Wordt geïdentificeerd…",
			view: "Bekijken en bedienen",
			viewOnly: "Bekijken",
			reboot: "Herstarten",
			rebootNow: "Nu herstarten",
			cancel: "Annuleren",
			failed: "Kan {panel} niet bereiken. Er is niets gewijzigd.",
			whyOffline: "De bediening is weer beschikbaar zodra het paneel opnieuw verbinding maakt.",
			whyRestarting: "De bediening is weer beschikbaar zodra het paneel weer beschikbaar is.",
			whyNoSession: "De bediening is weer beschikbaar zodra het paneel verbinding maakt met Panel Assistant.",
			refresh: "↻ Vernieuwen",
			close: "Sluiten",
			back: "← Terug",
			launcher: "Startscherm",
			androidSettings: "Android-instellingen",
			capturing: "Er wordt een schermafbeelding gemaakt…",
			tapHint: "Klik op de afbeelding om op die plek op het paneel te tikken.",
			viewOnlyHint: "Dit paneel kan zijn scherm weergeven, maar accepteert geen tikken op afstand.",
			shotFailed: "Het paneel heeft geen schermafbeelding verstuurd. Probeer Vernieuwen.",
			sendingTap: "Tik wordt verstuurd…",
			tapDone: "Tik verstuurd. Schermafbeelding bijgewerkt.",
			tapUnknown: "Het resultaat van de tik is onbekend. Er wordt een schermafbeelding gemaakt…",
			tapUnknownDone: "Het resultaat van de tik is onbekend. Dit is wat het paneel nu weergeeft.",
			sending: "Wordt verstuurd…",
			sentShort: "Verstuurd.",
			sent: "Verstuurd. Er wordt een schermafbeelding gemaakt…",
			sentDone: "Verstuurd. Schermafbeelding bijgewerkt.",
			commandFailed: "Het paneel heeft de opdracht niet uitgevoerd. Er is niets gewijzigd."
		}
	},
	pl: {
		sidebar: {
			reportOpen: "Wyślij do dewelopera",
			reportDisclosure: "Wysyłając raport, udostępniasz deweloperowi za pośrednictwem prywatnej usługi wsparcia dane panelu oraz wszystkie dostępne niedawne ostrzeżenia z panelu.",
			reportPreview: "Podgląd raportu",
			reportCopy: "Skopiuj raport",
			reportReference: "Numer referencyjny raportu",
			reportCopyReference: "Skopiuj numer referencyjny",
			reportClose: "Zamknij",
			reportSend: "Wyślij",
			reportLoading: "Przygotowywanie raportu…",
			reportSending: "Wysyłanie raportu…",
			reportSent: "Raport został wysłany.",
			reportRefresh: "Raport nie jest już dostępny. Zamknij i otwórz ponownie to okno, aby odświeżyć raport.",
			reportLoadFailed: "Nie udało się przygotować raportu. Zamknij i otwórz ponownie to okno, aby spróbować jeszcze raz.",
			reportSendFailed: "Nie udało się wysłać raportu. Wybierz „Wyślij”, aby spróbować ponownie.",
			reportCopied: "Skopiowano do schowka.",
			reportSelected: "Tekst jest zaznaczony. Użyj polecenia kopiowania na swoim urządzeniu.",
			title: "Panel Assistant",
			versionLabel: "{version} kompilacja {build}",
			menu: "Otwórz nawigację",
			choosePanel: "Panel",
			more: "Więcej opcji",
			addPanel: "Dodaj panel",
			integrationSettings: "Ustawienia integracji",
			device: "Urządzenie tego panelu w Home Assistant",
			showDevice: "Pokaż urządzenie",
			github: "GitHub",
			unreachable: "nieosiągalny",
			connectionDetails: "Szczegóły połączenia",
			connectionPoll: "Ostatnie udane sprawdzenie stanu: {time} ({age}).",
			connectionNoPoll: "Nie odnotowano żadnego udanego sprawdzenia stanu.",
			connectionSessionUp: "Panel ma aktywną sesję z Home Assistant.",
			connectionSessionDown: "Panel nie ma aktywnej sesji z Home Assistant.",
			connectionAttempt: "Home Assistant spróbował połączyć się z adresem {address}: {outcome}.",
			connectionNoAttempt: "Nie odnotowano bezpośredniego sprawdzenia stanu pod bieżącym adresem.",
			connectionSeconds: "{count} s temu",
			connectionMinutes: "{count} min temu",
			connectionHours: "{count} godz. temu",
			connectionDays: "{count} d temu",
			connectionTimeout: "upłynął limit czasu na sprawdzenie stanu",
			connectionRefused: "odrzucono połączenie",
			connectionTls: "nie udało się nawiązać bezpiecznego połączenia",
			connectionDns: "nie udało się rozwiązać nazwy hosta",
			connectionInvalid: "podczas sprawdzania stanu otrzymano nieprawidłową odpowiedź",
			connectionIdentity: "tożsamość urządzenia, które odpowiedziało, nie zgadza się z tożsamością tego panelu",
			connectionFailed: "sprawdzenie stanu nie powiodło się",
			connectionAnswered: "panel odpowiedział na próbę sprawdzenia stanu",
			restarting: "Ponowne uruchamianie ({reason})",
			restartingNext: "Ten panel automatycznie stanie się ponownie dostępny. Nie trzeba odświeżać strony.",
			not_loaded: "niewczytany",
			opening: "Otwieranie panelu {panel}…",
			loadingHint: "Chwileczkę",
			empty: "Nie podłączono jeszcze żadnych paneli.",
			failed: "Nie udało się otworzyć panelu. Wkrótce nastąpi kolejna próba.",
			admin: "Tę stronę musi otworzyć administrator.",
			unreachableBody: "Home Assistant nie może teraz połączyć się z tym panelem.",
			notLoadedBody: "Ten panel nie jest wczytany w Home Assistant.",
			closed: "Ten panel został zamknięty.",
			frameTitle: "Interfejs panelu",
			picklesStory: "Panda Pickles uciekł i rozrabia. Jest powolny i uparty, więc sprowadzenie go z powrotem może chwilę potrwać.",
			unreachableNext: "Sprawdź, czy panel jest włączony i połączony z twoją siecią.",
			notLoadedNext: "Otwórz Ustawienia integracji, aby sprawdzić połączenie tego panelu.",
			failedNext: "Poczekaj chwilę, aż spróbujemy ponownie, lub wybierz inny panel.",
			closedNext: "Wybierz inny panel lub poczekaj, aż ten panel połączy się ponownie.",
			pillOpening: "Otwieranie",
			pillUnreachable: "Nieosiągalny",
			pillNotLoaded: "Niewczytany",
			pillRetrying: "Ponawianie",
			pillClosed: "Zamknięty"
		},
		updateIndicator: {
			updateStatus: "Aktualizacje Panel Assistant",
			updatePrereleaseOn: "Aktualizacje do wersji przedpremierowych są włączone.",
			updatePrereleaseOff: "Aktualizacje do wersji przedpremierowych są wyłączone.",
			updatePrereleaseDisabled: "Na stronie urządzenia HACS w sekcji Wyłączone encje otwórz pozycję Wersja przedpremierowa. W jej ustawieniach włącz opcję Włączona i wybierz Aktualizuj. Gdy pojawi się przełącznik Wersja przedpremierowa, włącz go.",
			updatePrereleaseUnknown: "Stan aktualizacji do wersji przedpremierowych jest niedostępny.",
			updateOpenStore: "Otwórz ustawienia sklepu",
			updateOpenHacsDevice: "Otwórz urządzenie HACS",
			updateAvailable: "Panel Assistant {version} jest dostępny",
			updateInstalling: "Trwa instalowanie Panel Assistant {version}…",
			updateCurrent: "Masz wersję {version}.",
			updateNotes: "Informacje o wydaniu",
			updateInstall: "Zainstaluj…",
			updateRestartTitle: "Uruchom ponownie Home Assistant, aby dokończyć aktualizację",
			updateRestartDetail: "Wersja {installed} jest zainstalowana. Wersja {loaded} będzie działać do ponownego uruchomienia Home Assistant.",
			updateRestart: "Uruchom ponownie…",
			updateRestartConfirm: "Uruchomić ponownie Home Assistant teraz? Podczas ponownego uruchamiania będzie niedostępny.",
			updateRestartNow: "Uruchom ponownie",
			updateCancel: "Anuluj",
			updateRestartFailed: "Nie udało się ponownie uruchomić Home Assistant: {error}"
		},
		haInstall: {
			title: "Zainstaluj Panel Assistant na panelu",
			introduction: "Podłącz panel do tego komputera kablem USB. Nowe okno znajdzie panel i zainstaluje aplikację.",
			release: "Wersja",
			loading: "Wczytywanie wersji…",
			catalogError: "Nie udało się wczytać listy wersji.",
			empty: "Nie ma jeszcze dostępnych wersji. Spróbuj ponownie później.",
			choose: "Zalecana wersja",
			otherVersions: "Wybierz inną wersję",
			testing: "wersja testowa",
			devBuild: "dev",
			retry: "Spróbuj ponownie",
			start: "Kontynuuj",
			cancel: "Anuluj",
			ready: "",
			unavailable: "Instalator jest niedostępny. Zaktualizuj Panel Assistant, a potem spróbuj ponownie.",
			admin: "Poproś administratora Home Assistant o zainstalowanie paneli.",
			waiting: "Kontynuuj w nowym oknie.",
			preparing: "Przygotowywanie aplikacji…",
			downloading: "Przygotowywanie aplikacji…",
			verifying: "Przygotowywanie aplikacji…",
			verified: "Kontynuuj w nowym oknie.",
			installed: "Aplikacja Panel Assistant jest zainstalowana. Dokończ konfigurację panelu w otwartym przez ciebie oknie instalacji, a następnie zamknij tę kartę.",
			cancelled: "Anulowano.",
			popup_blocked: "Przeglądarka zablokowała nowe okno. Zezwól na wyskakujące okna dla tej strony, a potem naciśnij Kontynuuj.",
			invalid_request: "Najpierw wybierz wersję.",
			failed: "Nie udało się. Naciśnij Kontynuuj, aby spróbować ponownie."
		},
		installer: {
			title: "Skonfiguruj swój panel",
			preparing: "Przygotowywanie aplikacji…",
			preparingSlow: "Aplikacja nadal jest przygotowywana. Zostaw otwartą kartę Home Assistant.",
			connectHeading: "Podłącz swój panel",
			connectBody: "Podłącz panel do tego komputera kablem USB, a potem naciśnij Znajdź mój panel.",
			usbDebugging: "Debugowanie USB musi być włączone w opcjach programisty panelu.",
			usbDebuggingHelp: "Jak je włączyć",
			connect: "Znajdź mój panel",
			allowHeading: "Zezwól temu komputerowi",
			allowBody: "Na panelu zaznacz „Zawsze zezwalaj z tego komputera” i dotknij Zezwól, aby Panel Assistant mógł go później aktualizować bez kabla.",
			checkingPanel: "Sprawdzanie panelu…",
			confirmHeading: "Gotowe do instalacji",
			confirmBody: "To zainstaluje aplikację i ustawi ją jako ekran główny panelu. Panel Assistant nie usuwa ani nie wyłącza pozostałych aplikacji.",
			install: "Zainstaluj",
			restartedDifferentVersion: "Wcześniejsza próba instalacji używała innej wersji. Ta próba została odłożona na bok.",
			alreadyInstalledHeading: "Już zainstalowano",
			alreadyInstalledBody: "Ta wersja jest już na twoim panelu. Kontynuuj, aby dokończyć konfigurację; nic nie zostanie skopiowane ani zainstalowane ponownie.",
			continueSetup: "Kontynuuj",
			progressHeading: "Instalowanie",
			stepCopying: "Kopiowanie aplikacji na panel…",
			stepFinishingCopy: "Kończenie kopiowania…",
			stepInstalling: "Instalowanie…",
			stepStarting: "Uruchamianie aplikacji…",
			stepPermissions: "Zapewnianie aplikacji warunków do działania…",
			stepOpening: "Otwieranie konfiguracji panelu…",
			stepWebView: "Aktualizowanie silnika przeglądarki panelu…",
			stepWebViewUpdated: "Silnik przeglądarki panelu jest aktualny.",
			stepWebViewKept: "Silnik przeglądarki panelu pozostawiono bez zmian.",
			keepConnected: "Zostaw kabel podłączony do zakończenia.",
			doneHeading: "Zainstalowano",
			doneOpening: "Przechodzenie do konfiguracji panelu…",
			doneManual: "Dokończ konfigurację na ekranie panelu.",
			openSetup: "Otwórz konfigurację panelu",
			errorHeading: "Nie udało się",
			tryAgain: "Spróbuj ponownie",
			backToHa: "Wróć do Home Assistant",
			details: "Szczegóły dla pomocy technicznej",
			unsupported: "Ta przeglądarka nie może komunikować się z urządzeniami USB. Otwórz tę stronę w Chrome lub Edge na komputerze.",
			handoffFailure: "Nie udało się pobrać aplikacji z Home Assistant. Wróć do Home Assistant i zacznij od nowa.",
			noSelection: "Nie wybrano panelu. Naciśnij Znajdź mój panel i wybierz go z listy lub spróbuj innego kabla: niektóre kable zasilają panel, ale nie przesyłają danych.",
			connectionTimeout: "Panel nie odpowiedział. Sprawdź, czy kabel jest dobrze wpięty, lub wymień go: kabel może zasilać panel, a mimo to nie przesyłać danych.",
			disconnected: "Panel został odłączony. Podłącz go ponownie, poczekaj na jego uruchomienie, a potem naciśnij Spróbuj ponownie.",
			cancelled: "Anulowano.",
			pageClosed: "Strona została zamknięta.",
			progress: "Postęp",
			installProgress: "Postęp instalacji",
			licenses: "Licencje innych podmiotów",
			doneAnotherHomeAssistant: "Ten panel jest zalogowany do innej instancji Home Assistant. Zmień na panelu instancję Home Assistant i zaloguj się, aby połączyć go tutaj.",
			reconnectedHeading: "Panel Assistant znów ma dostęp do tego panelu",
			reconnectedBody: "Ten panel ma już aplikację, więc nic nie zostało zainstalowane. Home Assistant może go teraz aktualizować przez twoją sieć."
		},
		errors: {
			installErrorGeneric: "Coś poszło nie tak. Zostaw panel podłączony i naciśnij Spróbuj ponownie.",
			installErrorUsbBusy: "Inna aplikacja używa połączenia USB. Zamknij inne aplikacje korzystające z połączenia USB panelu, a następnie naciśnij Spróbuj ponownie.",
			installErrorBusy: "Panel jest zajęty inną instalacją. Poczekaj minutę, a potem spróbuj ponownie.",
			installErrorStorage: "Przeglądarka nie mogła zapisać postępu. Zezwól tej stronie na zapisywanie danych, a potem spróbuj ponownie.",
			installErrorTarget: "Podłączono inny panel. Podłącz ten sam panel co wcześniej i spróbuj ponownie.",
			installErrorArtifact: "Nie udało się sprawdzić pobranej aplikacji. Wróć do Home Assistant i zacznij od nowa.",
			installErrorNotClean: "Ten panel ma już aplikację. Zamiast instalować, zaktualizuj ją z Home Assistant.",
			installErrorIncompatible: "Ten panel nie może uruchomić tej wersji aplikacji.",
			installErrorConnection: "Połączenie z panelem zostało przerwane. Zostaw go podłączonego i naciśnij Spróbuj ponownie.",
			installErrorHealth: "Aplikacja jest zainstalowana, ale jeszcze się nie uruchomiła. Poczekaj chwilę, a potem spróbuj ponownie.",
			installErrorPermissions: "Aplikacja jest zainstalowana, ale nie udało się potwierdzić jej uprawnień. Ponowna próba jest bezpieczna: zostaw panel podłączony i naciśnij Spróbuj ponownie."
		},
		journey: {
			version: "Wersja",
			connect: "Połącz",
			install: "Zainstaluj",
			setup: "Skonfiguruj"
		},
		sidebarReason: {
			update: "aktualizacja",
			settings: "ustawienia",
			recovery: "odzyskiwanie",
			reboot: "restart systemu"
		},
		support: {
			stopped: "Zatrzymano",
			cause: "Przyczyna",
			failedCheck: "Nieudane sprawdzenie",
			error: "Błąd",
			release: "Wersja",
			panel: "Panel",
			copied: "Skopiowano",
			savedProgress: "Zapisany postęp",
			earlierCopy: "Wcześniejsza kopia",
			stagedCopy: "Przygotowana kopia",
			setAside: "Odłożono",
			alreadyInstalled: "Już zainstalowano",
			permissions: "Uprawnienia",
			setupAddress: "Adres konfiguracji",
			setupHandover: "Przekazanie konfiguracji",
			displaySizing: "Rozmiar wyświetlania i tekstu",
			networkAdb: "ADB przez sieć",
			copiedDetail: "Wysłano {bytes} bajtów; oczekiwanie na potwierdzenie panelu",
			none: "brak",
			setupMissing: "nie znaleziono; konfiguracja trwa dalej na panelu",
			webview: "WebView"
		},
		allPanels: {
			menu: "Menu",
			allPanels: "Wszystkie panele",
			panelsGroup: "Panele",
			tabOverview: "Przegląd",
			tabSettings: "Ustawienia",
			tabLogs: "Dzienniki",
			logsCard: "Dzienniki paneli",
			logsCardHelp: "Jedno miejsce docelowe i jeden poziom dziennika dla wszystkich paneli, również tych dodanych później. Gdy jako miejsce docelowe wybrano „Wyłączone”, karta „Dzienniki” pokazuje nowe wpisy na żywo tylko wtedy, gdy jest otwarta.",
			logsHelp: "Informacje o dziennikach paneli",
			close: "Zamknij",
			descDestination: "Miejsce, do którego każdy panel wysyła dzienniki.",
			descHost: "Nazwa lub adres serwera syslog albo pełny adres URL HTTP.",
			descPort: "Port syslog na tym serwerze.",
			descAlso: "Zachowuj kopię również w Home Assistant.",
			descAppLevel: "Najniższy poziom ważności wysyłanych komunikatów aplikacji.",
			descSystemLevel: "Najniższy poziom ważności wysyłanych komunikatów Androida.",
			destination: "Miejsce docelowe",
			destinationOff: "Wyłączone",
			destinationHomeAssistant: "Dziennik Home Assistant",
			destinationUdp: "Syslog (UDP)",
			destinationTcp: "Syslog (TCP)",
			destinationHttp: "HTTP",
			destinationSaved: "{endpoint} ({protocol}), zapisano na panelu „{panel}”",
			host: "Host lub adres URL HTTP",
			port: "Port",
			alsoHomeAssistant: "Zapisuj również w dzienniku Home Assistant",
			appLevel: "Poziom dziennika aplikacji",
			systemLevel: "Poziom dziennika systemu",
			levelOff: "Wyłączone",
			levelVerbose: "Szczegółowy",
			levelDebug: "Debugowanie",
			levelInfo: "Informacje",
			levelWarning: "Ostrzeżenie",
			levelError: "Błąd",
			levelFatal: "Krytyczny",
			saving: "Zapisywanie…",
			saved: "Zapisano. Panele wysyłające dzienniki połączą się ponownie, aby zastosować nowe ustawienie.",
			errorHost: "Podaj host lub adres URL HTTP.",
			errorSaved: "To zapisane miejsce docelowe nie jest już dostępne. Wybierz inne.",
			errorInvalid: "Sprawdź host, adres URL i port.",
			errorFailed: "Panel Assistant nie zapisał ustawienia. Spróbuj ponownie.",
			filterPanel: "Panel",
			filterSource: "Źródło",
			filterPriority: "Minimalny poziom",
			sourceAll: "Wszystkie źródła",
			sourceApp: "Aplikacja",
			sourceSystem: "System",
			sourceConsole: "Konsola przeglądarki",
			logsOff: "Gdy jako miejsce docelowe dzienników wybrano „Wyłączone”, ta karta pokazuje nowe wpisy na żywo tylko wtedy, gdy jest otwarta. Aby je zachować, wybierz miejsce docelowe w „Ustawieniach”.",
			logsNotConnected: "Panel „{panel}” nie jest połączony, więc teraz nie wysyła dzienników.",
			logsNotOffered: "Na panelu „{panel}” działa aplikacja, która nie wysyła swoich dzienników do Panel Assistant.",
			openSettings: "Zmień w Ustawieniach",
			logsHint: "Wiersze otrzymane przez Panel Assistant z każdego panelu od uruchomienia Home Assistant, od najnowszych, maksymalnie 500 na panel. Nie są zapisywane.",
			logsEmpty: "Nie ma jeszcze wpisów w dzienniku. Nowe wiersze pojawią się tutaj, gdy panele je wyślą.",
			tabEntities: "Filtr encji",
			tabProfiles: "Profile",
			tabBackups: "Kopie zapasowe",
			pause: "Wstrzymaj",
			resume: "Wznów",
			clear: "Wyczyść",
			follow: "Śledź nowe wpisy",
			filterText: "Filtruj wiersze",
			searchCard: "Panele znane innym aplikacjom",
			searchLabel: "Szukaj ich po uruchomieniu Home Assistant",
			descSearch: "Jednorazowo, 15 minut po uruchomieniu Home Assistant i tylko podczas jego bezczynności, Panel Assistant sprawdza urządzenia znane Fully Kiosk, Shelly, ESPHome i aplikacji Home Assistant Companion, a znalezione wśród nich panele proponuje w sekcji Wykryte. Nie łączy się z adresami, które już dodano. Otwarcie opcji Dodaj integrację zawsze uruchamia takie wyszukiwanie.",
			searchSaved: "Zapisano.",
			descriptions: "Opisy",
			gesturesCard: "Gesty",
			gestureAbout: "Informacje o geście „{gesture}”",
			gestureNothing: "Brak działania",
			gestureAdd: "Dodaj gest",
			gestureAddDesc: "Edges, two fingers, held corners and the wave. One-finger swipes and taps stay with the dashboard's cards. Fixed on every panel: bottom edge swipe up (navigation bar), seven taps top-left (unlock) and touch to wake.",
			gestureChoose: "Wybierz…",
			gestureRunsInHa: "Home Assistant wykonuje tę akcję, korzystając z nazwy i obszaru tego panelu.",
			gestureHelpHa: "Home Assistant uruchamia skrypty i automatyzacje, wykonuje akcje dotyczące obszaru i obsługuje zdarzenie gestu, korzystając z nazwy i obszaru panelu oraz wykonanego gestu. Dzięki temu jeden wybór działa w każdym pomieszczeniu.",
			gestureDiffers: "Inne ustawienie",
			gestureDiffersLine: "{panel}: {action}.",
			gestureReset: "Resetuj",
			gestureResetLabel: "Przywróć dla gestu „{gesture}” na panelu {panel} wartość z sekcji „Wszystkie panele”",
			gestureSaved: "Zapisano. Połączone panele zastosują ustawienie od razu, a pozostałe przy następnym połączeniu.",
			gestureResetDone: "Zresetowano. Panel znów korzysta z ustawienia z sekcji „Wszystkie panele”.",
			gestureErrorPanel: "Ten panel nie jest połączony, więc nie można teraz zresetować jego własnego ustawienia.",
			gestureErrorRefused: "Panel nie zresetował własnego ustawienia. Spróbuj ponownie.",
			gestureTriggerEdgeTop: "Pociągnięcie w dół od górnej krawędzi",
			gestureDescEdgeTop: "Zacznij w odległości do 24 dp od górnej krawędzi i pociągnij w dół.",
			gestureTriggerEdgeLeft: "Przesunięcie od lewej krawędzi do środka",
			gestureDescEdgeLeft: "Przesuń jednym palcem od lewej krawędzi.",
			gestureTriggerEdgeRight: "Przesunięcie od prawej krawędzi do środka",
			gestureDescEdgeRight: "Przesuń jednym palcem od prawej krawędzi.",
			gestureTriggerTwoLeft: "Przesunięcie dwoma palcami w lewo",
			gestureDescTwoLeft: "W dowolnym miejscu pulpitu.",
			gestureTriggerTwoRight: "Przesunięcie dwoma palcami w prawo",
			gestureDescTwoRight: "W dowolnym miejscu pulpitu.",
			gestureTriggerTwoUp: "Przesunięcie dwoma palcami w górę",
			gestureDescTwoUp: "W dowolnym miejscu pulpitu.",
			gestureTriggerTwoDown: "Przesunięcie dwoma palcami w dół",
			gestureDescTwoDown: "W dowolnym miejscu pulpitu.",
			gestureTriggerTwoDoubleTap: "Dwukrotne stuknięcie dwoma palcami",
			gestureDescTwoDoubleTap: "W dowolnym miejscu pulpitu.",
			gestureTriggerHoldTopLeft: "Przytrzymanie lewego górnego rogu",
			gestureDescHoldTopLeft: "Około jednej sekundy. Siedem szybkich stuknięć w tym miejscu nadal odblokowuje pulpit.",
			gestureTriggerHoldTopRight: "Przytrzymanie prawego górnego rogu",
			gestureDescHoldTopRight: "Około jednej sekundy.",
			gestureTriggerHoldBottomLeft: "Przytrzymanie lewego dolnego rogu",
			gestureDescHoldBottomLeft: "Około jednej sekundy.",
			gestureTriggerHoldBottomRight: "Przytrzymanie prawego dolnego rogu",
			gestureDescHoldBottomRight: "Około jednej sekundy.",
			gestureTriggerWave: "Machnięcie dłonią przy wyłączonym ekranie",
			gestureDescWave: "Przesuń dłonią nad panelem, gdy ekran jest wyłączony. Działa tylko na panelach z czujnikiem zbliżeniowym.",
			gestureGroupNavigation: "Nawigacja",
			gestureGroupDashboards: "Pulpity",
			gestureGroupScreen: "Ekran",
			gestureGroupPanel: "Panel",
			gestureGroupCameras: "Kamery",
			gestureGroupAssist: "Assist",
			gestureGroupScripts: "Skrypty",
			gestureGroupAutomations: "Automatyzacje",
			gestureGroupArea: "Obszar tego panelu",
			gestureGroupHomeAssistant: "Home Assistant",
			gestureGroupMedia: "Multimedia",
			gestureTargetDashboards: "Otwórz {name}",
			gestureTargetCameras: "Pokaż {name}",
			gestureTargetScripts: "Uruchom {name}",
			gestureTargetAutomations: "Wyzwól {name}",
			gestureActionBack: "Wróć",
			gestureActionNextView: "Następny widok",
			gestureActionPreviousView: "Poprzedni widok",
			gestureActionDefaultDashboard: "Pulpit domyślny",
			gestureActionReload: "Odśwież stronę",
			gestureActionSearch: "Szybkie wyszukiwanie",
			gestureActionWake: "Wybudź ekran",
			gestureActionScreenOff: "Wyłącz ekran",
			gestureActionScreensaver: "Uruchom lub zatrzymaj wygaszacz ekranu",
			gestureActionBrightnessUp: "Zwiększ jasność",
			gestureActionBrightnessDown: "Zmniejsz jasność",
			gestureActionNavbar: "Pokaż pasek nawigacji",
			gestureActionSettings: "Otwórz ustawienia panelu",
			gestureActionLauncher: "Program uruchamiający aplikacje",
			gestureActionLock: "Zablokuj lub odblokuj pulpit",
			gestureActionGuide: "Pokaż przewodnik po gestach",
			gestureActionAssist: "Uruchom Assist",
			gestureActionAssistStop: "Zatrzymaj Assist",
			gestureActionAreaLightsOff: "Wyłącz światła w tym obszarze",
			gestureActionAreaLightsOn: "Włącz światła w tym obszarze",
			gestureActionEvent: "Wyślij zdarzenie gestu",
			gestureActionPlayPause: "Odtwórz lub wstrzymaj multimedia na tym panelu"
		},
		entityFilter: /* @__PURE__ */ JSON.parse("{\"liveUnavailable\":\"Aktualizacje na żywo są niedostępne. Wyświetlane dane mogą być nieaktualne. Wczytaj ponownie, aby połączyć się ponownie.\",\"prototype\":\"Development\",\"notice\":\"v1.1 development. Each manual choice is stored in the authoritative dashboard document immediately. Stored choices do not change panel entity filters. Earlier preview choices are not imported.\",\"about\":\"Informacje o zapisanych wyborach\",\"details\":\"Szczegóły pulpitu\",\"title\":\"Filtr encji na serwerze\",\"dashboard\":\"Pulpit\",\"findings\":\"Wyniki analizy\",\"findingsHelp\":\"„Oznacz jako sprawdzone” zapisuje informację o sprawdzeniu wyniku tego typu w tym widoku. „Zatwierdź” zapisuje w danych pulpitu skończony zbiór encji wskazanych przez selektor. „Przywróć” usuwa oznaczenie sprawdzenia i cofa zatwierdzenie tego selektora. Filtry encji na panelach pozostaną bez zmian.\",\"noFindings\":\"Ta analiza nie wykazała żadnych ustaleń. Nie dowodzi to, że uwzględniono wszystkie encje, które pulpit może odczytać.\",\"entities\":\"Encje\",\"search\":\"Przeszukaj tę stronę\",\"entityId\":\"Identyfikator encji\",\"addPin\":\"Przypnij encję\",\"entitiesHelp\":\"Każda zmiana trybu jest zapisywana od razu. Tryb „Automatyczny” usuwa przypięcie lub wykluczenie. Tryb „Przypięta” zapisuje uwzględnienie encji, a „Wykluczona” zapisuje jej wykluczenie. Zaznacz encje, aby zmienić kilka naraz w jednej operacji. Zaznaczenia pozostają po przejściu na inną stronę. Możesz przypiąć identyfikator encji znanej Home Assistant, nawet jeśli encja nie ma bieżącego stanu. Wyszukiwanie filtruje tylko tę stronę.\",\"noEntities\":\"Brak pasujących encji.\",\"previous\":\"Poprzednia\",\"next\":\"Następna\",\"automatic\":\"Automatyczny\",\"pinned\":\"Przypięta\",\"excluded\":\"Wykluczona\",\"invalidEntity\":\"Wpisz identyfikator encji małymi literami, na przykład light.kitchen, o długości do 255 znaków.\",\"conflict\":\"Zapisane wybory zmieniono w innym miejscu. Wczytaj pulpit ponownie, zanim jeszcze raz wybierzesz działanie.\",\"unknownDashboard\":\"Ten pulpit nie jest już dostępny. Wczytaj ponownie listę pulpitów.\",\"confirmationRequired\":\"Wykluczenie wymaga aktualnej analizy pulpitu. Jeśli pulpit odwołuje się do tej encji, potrzebne jest również bieżące potwierdzenie jej wykluczenia. Wczytaj ponownie przed kolejną próbą.\",\"unavailable\":\"Aktualna analiza pulpitu jest niedostępna. Zapisywanie wykluczeń i zatwierdzeń selektorów jest niedostępne. Wczytaj ponownie, aby odświeżyć dostępne dane.\",\"invalidEdit\":\"Panel Assistant odrzucił próbę zapisania tego wyboru. Sprawdź wybór i spróbuj ponownie.\",\"failed\":\"Panel Assistant nie mógł zrealizować tego żądania. Wczytaj ponownie przed kolejną próbą.\",\"excludeConfirm\":\"Zapisany pulpit odwołuje się do encji {entity}. Zapisać dla niej wykluczenie? Filtry encji na panelach pozostaną bez zmian.\",\"loading\":\"Wczytywanie zapisanych danych pulpitu…\",\"noDashboards\":\"Brak dostępnych pulpitów.\",\"saving\":\"Zapisywanie wyboru…\",\"saved\":\"Zapisano ręczny wybór. Filtry encji na panelach pozostają bez zmian.\",\"configReference\":\"Odwołanie z pulpitu\",\"candidate\":\"Kandydat\",\"manual\":\"Zapisany ręczny wybór\",\"modeFor\":\"Tryb encji {entity}\",\"page\":\"{first}–{last} z {total}\",\"summary\":\"Odwołania z pulpitu: {static} · Kandydaci: {candidates} · Zapisane przypięcia: {pins} · Zapisane wykluczenia: {exclusions}\",\"analyzedAt\":\"Przeanalizowano {time} · rewizja {revision}\",\"notAnalyzed\":\"Tego pulpitu jeszcze nie przeanalizowano.\",\"findingSource\":\"Widok: {view} · {source}\",\"findingSize\":\"Liczba: {size}\",\"findingLimit\":\"Liczba: {size} · limit: {limit}\",\"reload\":\"Wczytaj ponownie\",\"snapshotChanged\":\"Dane pulpitu zmieniły się podczas przechodzenia między stronami. Wczytaj je ponownie, aby kontynuować.\",\"staleIncarnation\":\"Ten pulpit został zastąpiony. Wczytaj ponownie, zanim jeszcze raz wybierzesz działanie.\",\"unknownEntity\":\"Home Assistant nie zna tego identyfikatora encji. Opcje „Przypięta” i „Wykluczona” wymagają bieżącego stanu encji lub wpisu w rejestrze encji.\",\"storageError\":\"Panel Assistant nie mógł potwierdzić zapisu. Wczytaj ponownie, aby sprawdzić zapisane wybory.\",\"unauthorized\":\"Wymagany jest dostęp administratora. Wczytaj ponownie po przywróceniu dostępu.\",\"observed\":\"Zaobserwowana\",\"refreshed\":\"Zapisane dane pulpitu wczytano ponownie. Filtry encji na panelach pozostają bez zmian.\",\"findingAcknowledge\":\"Oznacz jako sprawdzone\",\"findingAccept\":\"Zatwierdź\",\"findingRestore\":\"Przywróć\",\"findingAcknowledged\":\"Sprawdzono\",\"findingAccepted\":\"Zatwierdzono\",\"findingStale\":\"Zatwierdzenie nieaktualne\",\"findingAbsent\":\"Brak w bieżącej analizie\",\"findingPending\":\"Brak zapisanej decyzji\",\"findingAcceptConfirm\":\"Zapisać zatwierdzenie encji wskazanych przez ten selektor ({size}, {source})? Zmieni to zapisane dane pulpitu. Filtry encji na panelach pozostaną bez zmian.\",\"findingSaved\":\"Zapisano decyzję dotyczącą wyniku analizy. Filtry encji na panelach pozostają bez zmian.\",\"findingChanged\":\"Ten wynik analizy zmienił się lub jest już niedostępny. Wczytaj ponownie, zanim jeszcze raz wybierzesz działanie.\",\"findingNotAcceptable\":\"Tego wyniku nie można zatwierdzić. Wczytaj ponownie, aby sprawdzić aktualną analizę.\",\"findingConfirmationRequired\":\"Zatwierdzenie wymaga aktualnej analizy pulpitu oraz bieżącego potwierdzenia. Wczytaj ponownie przed kolejną próbą.\",\"retiredTitle\":\"Wycofane pulpity\",\"retiredLoad\":\"Załaduj katalog wycofanych dokumentów\",\"retiredHelp\":\"Sprawdź dawne przypięcia. Przejęcie doda je do bieżącego dokumentu tego samego pulpitu z zachowaniem pierwszeństwa bieżących wykluczeń. Zarchiwizowane wykluczenia i decyzje dotyczące wyników analizy nie zostaną skopiowane. Filtry encji na panelach pozostaną bez zmian.\",\"retiredEmpty\":\"Brak wycofanych dokumentów.\",\"retiredInspect\":\"Sprawdź przypięcia\",\"retiredAt\":\"Wycofano {time} · instancja {incarnation}\",\"retiredCounts\":\"Zarchiwizowane przypięcia: {pins} · Zarchiwizowane wykluczenia: {exclusions}\",\"retiredNoPins\":\"Ten wycofany dokument nie zawiera przypięć.\",\"retiredAdopt\":\"Przejmij zarchiwizowane przypięcia\",\"retiredTargetRequired\":\"Wybierz bieżący dokument tego pulpitu, aby przejąć jego zarchiwizowane przypięcia.\",\"retiredConfirm\":\"Przejąć wszystkie zarchiwizowane przypięcia ({pins}) z pulpitu {dashboard} ({incarnation}) do jego bieżącego dokumentu? Bieżące wykluczenia zachowują pierwszeństwo. Zarchiwizowane wykluczenia i decyzje dotyczące wyników analizy nie zostaną skopiowane. Filtry encji na panelach pozostaną bez zmian.\",\"retiredSaved\":\"Liczba zapisanych przypięć: {added}. Już przypięte: {already}. Pominięte ze względu na bieżące wykluczenia: {skipped}. Filtry encji na panelach pozostają bez zmian.\",\"retiredNotFound\":\"Ten wycofany dokument nie jest już dostępny. Załaduj ponownie katalog wycofanych dokumentów.\",\"retirementPending\":\"Wycofywanie nie zostało ukończone. Przypięć jeszcze nie można przejąć. Wczytaj ponownie po zakończeniu wycofywania.\",\"retiredInvalid\":\"Nie udało się zweryfikować tego wycofanego dokumentu. Jego przypięć nie można przejąć.\",\"retiredAttribution\":\"Dawny wybór: {mode} · {actor} · {time}\",\"activateExclusion\":\"Aktywuj wykluczenie\",\"inactiveLabel\":\"Nieaktywne wykluczenie · {reason} · {time}\",\"inactiveUnknown\":\"Nieaktywne wykluczenie · szczegóły niedostępne\",\"inactivePanelConflict\":\"Konflikt z panelem\",\"inactivePreviouslyServed\":\"Panel był już obsługiwany przez serwer\",\"inactiveUnverifiedImport\":\"Zaimportowane wykluczenie wymaga sprawdzenia\",\"inactiveConfirm\":\"Aktywować nieaktywne wykluczenie encji {entity} na pulpicie {dashboard}? Poprzedni powód: {reason} · {time}. {impact} Aktywacja usunie ewentualne bieżące przypięcie tej encji i zapisze wykluczenie jako aktywne. Filtry encji na panelach pozostaną bez zmian.\",\"inactiveStaticImpact\":\"Bieżąca konfiguracja pulpitu odwołuje się do tej encji. Aktywacja wykluczy to odwołanie z zapisanych danych pulpitu.\",\"inactiveSaved\":\"Wykluczenie aktywowano i zapisano. Filtry encji na panelach pozostają bez zmian.\",\"inactiveChanged\":\"To nieaktywne wykluczenie zmieniło się lub jest już niedostępne. Wczytaj ponownie przed jego aktywacją.\",\"inactiveConfirmationRequired\":\"Aktywacja wymaga bieżącej decyzji o nieaktywnym wykluczeniu i aktualnego potwierdzenia pulpitu. Wczytaj ponownie przed kolejną próbą.\",\"inactiveCount\":\"Nieaktywne wykluczenia: {count}\",\"retiredRemove\":\"Usuń zarchiwizowany wpis\",\"retiredRemoveHelp\":\"Trwale usuń ten zarchiwizowany wpis. Bieżący pulpit i filtry encji na panelach pozostaną bez zmian.\",\"retiredRemoveConfirm\":\"Trwale usunąć zarchiwizowany wpis pulpitu {dashboard} (instancja {incarnation})? Zostaną usunięte jego zarchiwizowane przypięcia, wykluczenia oraz decyzje dotyczące wyników analizy. Tej operacji nie można cofnąć. Bieżący pulpit i filtry encji na panelach pozostaną bez zmian.\",\"retiredRemoved\":\"Zarchiwizowany wpis usunięty.\",\"retiredRemovalMarker\":\"Usuwanie nieukończone · {actor} · {time}\",\"retiredRemoveRetry\":\"Ponów usuwanie\",\"retiredRemovalPending\":\"Usuwanie tego zarchiwizowanego wpisu nie zostało ukończone. Odśwież dane, załaduj katalog i wybierz „Ponów usuwanie”. Podgląd i przejęcie przypięć są niedostępne.\",\"statusUnavailable\":\"Niedostępne\",\"documentTitle\":\"Tytuł pulpitu: {title}\",\"documentKey\":\"Klucz pulpitu: {key}\",\"registrationStatus\":\"Rejestracja: {status}\",\"registrationRegistered\":\"Zarejestrowano\",\"registrationMissing\":\"Brak\",\"registrationReplaced\":\"Zastąpiono\",\"observedCount\":\"Zachowane obserwacje: {count}\",\"clearObserved\":\"Wyczyść obserwacje z procesu uczenia\",\"clearObservedConfirm\":\"Wyczyścić wszystkie obserwacje z procesu uczenia dla pulpitu {dashboard} ({count})? Surowe dane diagnostyczne i ręczne wybory zostaną zachowane. Tej operacji nie można cofnąć. Filtry encji na panelach pozostaną bez zmian.\",\"observedCleared\":\"Wyczyszczono obserwacje z procesu uczenia. Surowe dane diagnostyczne i ręczne wybory zostały zachowane. Filtry encji na panelach pozostają bez zmian.\",\"reportDay\":\"Dzień raportowania {day}\",\"lastChange\":\"Ostatnia zmiana zbioru encji w dokumencie: {time} · dodano: {added} · usunięto: {removed} · {reasons}\",\"discoveryTitle\":\"Jak wykrywa się encje\",\"discoveryHelp\":\"Panel Assistant wykrywa encje używane na tym pulpicie na podstawie danych z trzech źródeł. Każdy wiersz pokazuje, kiedy ostatnio wykryto encje w danym źródle.\",\"discoveryServer\":\"Ostatni odczyt konfiguracji pulpitu: {time}. Liczba znalezionych encji: {count}. Konfiguracja jest odczytywana przy zapisywaniu pulpitu i co najmniej raz na godzinę.\",\"discoveryServerNever\":\"Konfiguracja pulpitu nie została jeszcze odczytana.\",\"discoveryPanel\":\"Raporty z paneli: łączna liczba zgłoszonych encji to {count}, a ostatni raport pochodzi z {time}. Liczba encji dodanych automatycznie do filtra, ponieważ panel ich potrzebował: {added}. Poza filtrem: {outside}.\",\"discoveryPanelNone\":\"Raporty z paneli: w ciągu ostatnich 30 dni żaden panel nie przesłał raportu dotyczącego tego pulpitu.\",\"discoveryBrowser\":\"Edytor pulpitu i przeglądarki: liczba zaobserwowanych encji to {count}, a ostatnia obserwacja pochodzi z {time}. Spośród nich poza filtrem: {outside}.\",\"discoveryBrowserNone\":\"Edytor pulpitu i przeglądarki nie są monitorowane. Panel Assistant nie dodaje skryptu do stron Home Assistant, więc podczas edycji pulpitu nie są rejestrowane żadne encje. Zapisanie pulpitu uruchamia opisany powyżej odczyt konfiguracji.\",\"lastChangeUnavailable\":\"Ostatnia zmiana zbioru encji w dokumencie: {status}\",\"coverageStatus\":\"Pokrycie: {status}\",\"coverageUnqualified\":\"Niepotwierdzone\",\"panelConvergence\":\"Zgodność stanu paneli: {status}\",\"bulkPin\":\"Przypnij wybrane\",\"bulkAutomatic\":\"Tryb automatyczny dla wybranych\",\"bulkExclude\":\"Wyklucz wybrane\",\"bulkSelectFirst\":\"Najpierw wybierz co najmniej jedną encję.\",\"bulkInactive\":\"W przypadku {count} z wybranych encji wykluczenie czeka na aktywację. Aktywuj każde wykluczenie w odpowiednim wierszu lub odznacz daną encję.\",\"bulkExcludeConfirmOne\":\"Zapisać wykluczenie dla {count} wybranej encji? Filtry encji na panelach pozostaną bez zmian.\",\"bulkExcludeConfirmOther\":\"Zapisać wykluczenie dla wybranych encji ({count})? Filtry encji na panelach pozostaną bez zmian.\",\"bulkExcludeReferenced\":\"Zapisany pulpit odwołuje się do {count} spośród nich.\",\"bulkSaved\":\"Liczba ręcznych wyborów zmienionych i zapisanych w jednej operacji: {changed} z {requested}. Filtry encji na panelach pozostały bez zmian.\",\"bulkSavedSkippedOne\":\"Liczba ręcznych wyborów zmienionych i zapisanych w jednej operacji: {changed} z {requested}. Jeden wiersz pozostał bez zmian, ponieważ Home Assistant nie zna encji o tej nazwie. Filtry encji na panelach pozostały bez zmian.\",\"bulkSavedSkippedOther\":\"Liczba ręcznych wyborów zmienionych i zapisanych w jednej operacji: {changed} z {requested}. Pozostawiono bez zmian {skipped} spośród tych wierszy, ponieważ Home Assistant nie zna encji o tych nazwach. Filtry encji na panelach pozostały bez zmian.\",\"selectedNone\":\"Nic nie wybrano\",\"selectedOne\":\"Wybrano: {count}\",\"selectedOther\":\"Wybrano: {count}\",\"selectPage\":\"Zaznacz wszystkie widoczne encje\",\"selectEntity\":\"Zaznacz {entity}\",\"columnEntity\":\"Encja\",\"columnChanges\":\"Zmiany\",\"columnBytes\":\"Dane\",\"columnPeriod\":\"ostatnia godzina / ostatnia doba\",\"columnReason\":\"Powód wyświetlenia\",\"columnLastRead\":\"Ostatni odczyt\",\"columnMode\":\"Tryb\",\"notRecorded\":\"Brak zapisu\",\"volumeNote\":\"Wartości w kolumnach Zmiany i Dane pochodzą z rejestratora Home Assistant. Obejmują zmiany stanu encji zarejestrowane w ciągu ostatniej godziny i ostatniej doby oraz rozmiar stanu i atrybutów powiązanych z tymi zmianami. Pozwalają oszacować, co otrzymuje panel subskrybujący daną encję. Zielony, pomarańczowy i czerwony odpowiadają kolejno dolnej, środkowej i górnej jednej trzeciej encji na tym pulpicie. Ponowne wczytanie pobiera nowsze wartości. Home Assistant oblicza je nie częściej niż raz na pięć minut.\",\"volumeUnavailable\":\"Kolumny Zmiany i Dane nie pokazują wartości, ponieważ rejestrator Home Assistant nie działa.\",\"lastReadReportDay\":\"Ostatni odczyt: {day}\"}"),
		profiles: /* @__PURE__ */ JSON.parse("{\"title\":\"Profile sprzętu\",\"note\":\"Współdzielone profile po zapisaniu automatycznie aktualizują przypisane panele. Panele offline aktualizują się po ponownym połączeniu. Dostarczone profile pozostają niezmienione; dostosuj kopię. Aby przywrócić panel, użyj poniższej sekcji „Migracja i przywracanie”.\",\"about\":\"Informacje o profilach sprzętu\",\"library\":\"Profile i historia wersji\",\"librarySize\":\"Zapisane dane YAML: {size}\",\"delete\":\"Usuń wersję\",\"deleteConfirm\":\"Trwale usunąć tę wersję profilu „{profile}” z biblioteki Home Assistant? Kopie na panelach pozostaną na miejscu. Panel może nadal potrzebować kopii z biblioteki do odzyskiwania.\",\"deleted\":\"Wersja została usunięta z biblioteki.\",\"new\":\"Nowy profil\",\"fork\":\"Edytuj kopię\",\"discard\":\"Odrzuć zmiany\",\"yaml\":\"YAML profilu (wklej YAML, aby zaimportować)\",\"save\":\"Zapisz profil\",\"target\":\"Panel docelowy\",\"inspect\":\"Odśwież stan panelu\",\"preview\":\"Sprawdź dla panelu\",\"deliver\":\"Prześlij do panelu\",\"panelProfiles\":\"Profile na tym panelu\",\"capture\":\"Skopiuj wersję z panelu do biblioteki\",\"activate\":\"Aktywuj wersję z biblioteki (uruchom aplikację ponownie)\",\"chooseProfile\":\"Wybierz profil lub wersję\",\"choosePanel\":\"Wybierz panel\",\"stock\":\"Dostarczone\",\"custom\":\"Własne\",\"offline\":\"offline\",\"stockHelp\":\"Dostarczone wersje pozostają bez zmian. Edycja zapisuje własną wersję.\",\"customHelp\":\"Edycja najnowszej wersji aktualizuje wszystkie korzystające z niej panele. Podczas zapisywania zachowywane są wcześniejsze wersje, których panel może potrzebować.\",\"unsaved\":\"Niezapisane zmiany. Użyj opcji „Sprawdź”, aby je przetestować bez zapisywania. Zapisanie udostępnionego profilu aktualizuje panele, które z niego korzystają.\",\"keepDraft\":\"Przed wybraniem innego profilu zapisz lub odrzuć zmiany.\",\"forkHelp\":\"Edytuj i zapisz niezależny profil niestandardowy. Panele korzystające z oryginału zachowają obecny profil.\",\"failed\":\"Operacja nie powiodła się. Odśwież i spróbuj ponownie.\",\"working\":\"Przetwarzanie…\",\"saved\":\"Profil zapisany w bibliotece.\",\"refreshed\":\"Odświeżono stan panelu.\",\"validated\":\"Otrzymano wynik sprawdzenia. Przejrzyj szczegóły przed przesłaniem.\",\"delivered\":\"Przesłano wersję. Zachowano bieżący profil panelu.\",\"activationRequested\":\"Zażądano aktywacji. Po ponownym uruchomieniu aplikacji odśwież stan, aby sprawdzić aktywną wersję.\",\"refused\":\"Panel nie ukończył tej operacji. Przejrzyj szczegóły.\",\"activationState\":\"Stan aktywacji\",\"active\":\"Aktywny profil\",\"reportedProfile\":\"Zgłoszony profil\",\"reload\":\"Odśwież bibliotekę i przypisania\",\"profileType\":\"Dostarczony typ panelu\",\"chooseType\":\"Wybierz typ panelu\",\"assignType\":\"Użyj profilu jako wspólnego domyślnego dla typu\",\"clearType\":\"Usuń wspólną domyślną rewizję typu\",\"assignPanel\":\"Użyj profilu na tym panelu\",\"clearPanel\":\"Usuń wyjątek panelu\",\"storedAssignments\":\"Zapisane przypisania (wyjątek panelu ma pierwszeństwo)\",\"desired\":\"Żądany profil\",\"assignmentSaved\":\"Przypisanie zapisane. Przypisane panele zaktualizują się automatycznie.\",\"offlineDesired\":\"Panel jest offline. Zapisane przypisanie zostaje zachowane i zastosowane po ponownym połączeniu. Uruchomiony profil nie został jeszcze potwierdzony.\",\"reconcile\":\"Prześlij przypisaną rewizję do tego panelu\",\"reconcileResult\":\"Otrzymano wyniki dostarczenia. Przypisane panele aktualizują się także automatycznie; sprawdź poniżej potwierdzony stan działania.\",\"migrate\":\"Skopiuj inwentarz panelu do biblioteki\",\"migration\":\"Odśwież potwierdzenie kopiowania\",\"migrationComplete\":\"Kopiowanie wyeksportowanego inwentarza zakończone.\",\"migrationIncomplete\":\"Kopiowanie niepełne. Zachowane lokalne rewizje i odwołania do odzyskiwania są wymienione poniżej.\",\"migrationBound\":\"Przechwycenie zachowuje oryginalne wersje i odwołania do odzyskiwania. Zgodne ustawienia efektywne mogą współdzielić jeden zarządzany profil. To potwierdzenie nie jest pełną kopią zapasową i nie pozwala usunąć oryginałów z panelu.\",\"noMigration\":\"Brak potwierdzenia kopiowania inwentarza dla tego panelu.\",\"recovery\":\"Zachowane bajty odzyskiwania\",\"chooseRecovery\":\"Wybierz wersję\",\"recoveryHelp\":\"Bajty odzyskiwania są przechowywane oddzielnie od użytecznych profili biblioteki. Eksport zachowuje dokładnie zapisany YAML; nie sprawdza go, nie przypisuje ani nie aktywuje.\",\"export\":\"Eksportuj dokładny YAML odzyskiwania\",\"exported\":\"Wyeksportowano dokładny YAML odzyskiwania.\",\"storageLoading\":\"Wczytywanie magazynu profili…\",\"storageReady\":\"Magazyn profili umożliwia zapis.\",\"storageReadOnly\":\"Magazyn profili jest tylko do odczytu. Zapisywanie i przypisywanie jest wyłączone. Nadal możesz przeglądać i sprawdzać profile.\",\"storageUnreadable\":\"Nie można odczytać magazynu profili. Centralne zmiany są wyłączone. Wyświetlone dostarczone profile nie oznaczają pustej, sprawnej biblioteki. Odśwież po przywróceniu magazynu.\",\"conflict\":\"Biblioteka się zmieniła. Wersja robocza została zachowana, a przypisania odświeżone. Sprawdź bieżący stan, a następnie jawnie ponów zamierzoną czynność.\",\"selection\":\"Wybór profilu na panelu\",\"stateAssigned\":\"Rewizja przypisana\",\"stateUnassigned\":\"Brak przypisania\",\"stateAmbiguous\":\"Przypisanie jest niejednoznaczne: pasuje wiele typów panelu lub domyślnych rewizji. Sprawdź pasujące typy i wspólne rewizje domyślne; w razie potrzeby ustaw jawny wyjątek dla panelu.\",\"statePending\":\"Oczekiwanie na automatyczną aktualizację profilu\",\"stateDelivered\":\"Rewizja przesłana; aktywacja bez zmian\",\"stateRefused\":\"Przesyłanie odrzucone\",\"assignmentChanged\":\"Przypisania zmieniły się podczas przesyłania. Ukończone przesyłania są zachowane poniżej. Bieżące przypisania zostały odświeżone; sprawdź je przed jawnym ponowieniem próby.\",\"validate\":\"Sprawdź\",\"validating\":\"Sprawdzanie YAML…\",\"validationNeedsPanel\":\"Do sprawdzenia potrzebny jest połączony panel. Wybierz go w polu „Sprawdź na”.\",\"valid\":\"Profil jest prawidłowy.\",\"incompatible\":\"Profil jest niezgodny; rozwiąż zgłoszone problemy.\",\"invalidProfile\":\"Nieprawidłowy profil\",\"noIssues\":\"Sprawdzenie nie wykazało problemów.\",\"notValidated\":\"Jeszcze nie sprawdzono. Użyj opcji „Sprawdź”, aby przetestować ten YAML na panelu bez zapisywania.\",\"yamlChanged\":\"Zmieniono YAML. Sprawdź go przed zapisaniem.\",\"yamlChangedIssue\":\"Zmieniono YAML. Sprawdź go, aby odświeżyć listę problemów.\",\"lineColumn\":\"wiersz {line}:{column}\",\"deliverSection\":\"Narzędzia panelu\",\"assignSection\":\"Wspólna domyślna rewizja typu\",\"assignHelp\":\"Używaj jednego współdzielonego profilu dla paneli pasujących do tego samego dostarczonego typu. Zapis zmian automatycznie aktualizuje wszystkie panele korzystające z tego profilu.\",\"panelOverrideSection\":\"Użyj innego profilu dla jednego panelu\",\"panelOverrideHelp\":\"Każdy panel może używać innego kompletnego profilu. Wybierz cel w Narzędziach panelu i ustaw wyjątek. Usunięcie go przywraca wspólny profil domyślny dla typu.\",\"effectiveTypeDefault\":\"Obowiązujące źródło: wspólna domyślna rewizja typu\",\"effectivePanelOverride\":\"Obowiązujące źródło: wyjątek dla panelu\",\"effectiveUnassigned\":\"Obowiązujące źródło: brak przypisania\",\"effectiveAmbiguous\":\"Obowiązujące źródło: nierozstrzygnięte dopasowanie typów\",\"effectiveUnavailable\":\"Obowiązujące źródło: nieustalone na nowo\",\"selectAuto\":\"Wybierz automatycznie\",\"rollback\":\"Przywróć profil\",\"selectAutoConfirm\":\"Włączyć automatyczny wybór profilu na panelu {panel}? Aplikacja panelu może uruchomić się ponownie.\",\"rollbackConfirm\":\"Przywrócić ostatni działający profil panelu {panel}? Aplikacja panelu może uruchomić się ponownie.\",\"automaticRecoveryUncertain\":\"Ten panel nie zgłasza, którego profilu użyje automatyczny wybór. Domyślny profil Panel Assistant może zastąpić profil wybrany przez panel.\",\"centralRecoveryManaged\":\"Centralne przypisanie lub zasady dotyczące profilu domyślnego mogą mieć pierwszeństwo przed tą operacją przywracania.\",\"recoverySection\":\"Migracja i przywracanie\",\"validationTitle\":\"Sprawdzanie\",\"comparedActive\":\"Porównanie z aktywnym profilem\",\"comparePending\":\"Sprawdź bieżący YAML, aby porównać go z aktywnym profilem.\",\"compareNoChanges\":\"Brak zmian znaczeniowych względem aktywnego profilu.\",\"compareUnset\":\"(nie ustawiono)\",\"saveFollowers\":\"Zapis automatycznie aktualizuje panele korzystające z tego profilu (liczba paneli: {count}). Panele offline aktualizują się po ponownym połączeniu.\",\"saveProfile\":\"Zapis tworzy kolejną wersję tego współdzielonego profilu. Korzystające z niego panele aktualizują się automatycznie.\",\"copyHelp\":\"To niezależna kopia. Panele korzystające z oryginału zachowają obecny profil.\",\"openProfileFirst\":\"Profil nie jest otwarty w edytorze. Wybierz go ponownie, aby go wysłać.\",\"saveNew\":\"Zapisanie spowoduje dodanie nowego własnego profilu.\",\"sharedReplaced\":\"Ktoś zmienił lub usunął ten profil po jego otwarciu. Użyj opcji „Edytuj kopię”, aby zachować zmiany jako nowy profil, lub „Odrzuć zmiany”, aby wczytać bieżącą wersję.\",\"copyNeedsChange\":\"Ten YAML już istnieje jako profil niestandardowy. Zmień kopię przed zapisaniem; istniejące profile i korzystające z nich panele pozostaną bez zmian.\",\"revisionHistory\":\"Poprzednia wersja (tylko do odczytu); edytuj kopię, aby używać jej osobno.\",\"followingSection\":\"Automatyczne aktualizacje profili\",\"followingHelp\":\"Dostarczone profile automatycznie pobierają aktualizacje dystrybucji. Wspólne profile podążają za zapisanymi zmianami. Tutaj są wyświetlane tylko panele oczekujące lub wymagające uwagi.\",\"desiredRevision\":\"Żądana wersja\",\"appliedRevision\":\"Potwierdzona uruchomiona wersja\",\"stateOffline\":\"Oczekiwanie na ponowne połączenie panelu\",\"stateApplying\":\"Stosowanie profilu\",\"stateApplied\":\"Zastosowano\",\"stateRejected\":\"Profil odrzucony; zachowano ostatni działający profil\",\"stateRolledBack\":\"Profil wycofany; zachowano ostatni działający profil\",\"stateUnsupported\":\"Automatyczne profile wymagają aktualizacji aplikacji panelu\",\"stateError\":\"Aktualizacja profilu nie powiodła się\",\"stateUnknown\":\"Niepotwierdzone\",\"noFollowers\":\"Brak dostępnych paneli.\",\"discoveryActive\":\"Reguły wykrywania z profili są aktywne.\",\"discoveryPending\":\"Reguły wykrywania z profili czekają na uruchomienie.\",\"discoveryFailed\":\"Nie udało się uruchomić niektórych reguł wykrywania z profili.\",\"discoverySection\":\"Wykrywanie\",\"migrationGroups\":\"Zgodne ustawienia efektywne współdzielą jeden profil. Oryginalne wersje i etykiety pozostają w potwierdzeniu.\",\"sourceRevisions\":\"Oryginalne wersje\",\"savedFollowing\":\"Profil zapisany. Korzystające z niego panele aktualizują się automatycznie.\",\"historical\":\"Poprzednia wersja\",\"editingShared\":\"Edycja współdzielonego profilu\",\"fleetHelp\":\"Zacznij od profili zgłaszanych przez Twoje panele i ich zapisanych przypisań. Wyłącz przełącznik, aby przeglądać resztę biblioteki.\",\"fleetReading\":\"Odczytywanie profili z Twoich paneli…\",\"fleetUnknown\":\"Nie udało się odczytać niektórych paneli. Nie wiadomo, jakich profili obecnie używają.\",\"fleetEmpty\":\"Nie zgłoszono ani nie przypisano pasujących profili z biblioteki. Wyłącz przełącznik, aby przeglądać wszystkie profile, lub skopiuj rewizję panelu do biblioteki za pomocą narzędzi panelu.\",\"fleetOnlyOnPanel\":\"Ta konkretna rewizja znajduje się tylko na panelu. Użyj narzędzi panelu, aby skopiować ją do biblioteki.\",\"fleetCount\":\"Liczba paneli zgłaszających ten profil: {count}\",\"usageSection\":\"Gdzie ten profil jest używany\",\"usageHelp\":\"Profile zgłaszane przez panele i zapisane przypisania są wyświetlane oddzielnie. Sama zgodność sprzętu nie oznacza, że profil jest używany.\",\"usageNone\":\"Żaden panel nie zgłosił tego profilu.\",\"usageFollowing\":\"Podążają za tym profilem\",\"usageLastObserved\":\"Ostatnio zaobserwowany profil; bieżące użycie nie jest potwierdzone\",\"updatesSummary\":\"Zarejestrowane panele: {enrolled} z {total} · aktualne: {current} · oczekujące: {waiting} · wymagające uwagi: {attention}\",\"updateSource\":\"Źródło aktualizacji\",\"sourceSupplied\":\"Dostarczony profil automatycznie\",\"sourceType\":\"Wspólny profil domyślny typu\",\"sourcePanel\":\"Nadpisanie dla panelu\",\"sourceAssigned\":\"Zapisane przypisanie\",\"sourceNotEnrolled\":\"Nieobjęty aktualizacjami\",\"stateCurrent\":\"Aktualny\",\"runningUnknown\":\"Uruchomiony profil niepotwierdzony\",\"updateTarget\":\"Cel aktualizacji\",\"stateNotEnrolled\":\"Nieobjęty aktualizacjami\",\"effectiveSupplied\":\"Efektywne źródło: dostarczony automatyczny profil domyślny\",\"viewFleetOnly\":\"Tylko profile używane przez Twoje panele\",\"panelsSection\":\"Twoje panele\",\"panelsHelp\":\"Panel automatycznie używa profilu dopasowanego do sprzętu, chyba że wybierzesz tutaj inny profil.\",\"panelsCount\":\"Panele: {count}\",\"panelsAttention\":\"Wymagają uwagi: {count}\",\"panelsOffline\":\"{count} offline\",\"columnPanel\":\"Panel\",\"columnProfile\":\"Profil\",\"columnState\":\"Stan\",\"profileFor\":\"Profil panelu {panel}\",\"automatic\":\"Automatycznie\",\"automaticNamed\":\"Automatycznie · {profile}\",\"everyType\":\"{profile} · wszystkie panele typu {type}\",\"stateUpToDate\":\"Aktualny\",\"stateRunning\":\"Aktywny\",\"offlineShort\":\"Offline\",\"updatesOnReconnect\":\"Profil zostanie zaktualizowany po ponownym połączeniu panelu\",\"keptLastWorking\":\"Zachowano ostatni działający profil\",\"sendAgain\":\"Wyślij ponownie\",\"editSection\":\"Edytuj profil\",\"profileMenu\":\"Profil\",\"groupUsed\":\"Używane przez Twoje panele\",\"groupEarlier\":\"Wcześniejsze wersje profilu {profile}\",\"groupCustom\":\"Inne własne profile\",\"groupSupplied\":\"Inne dostarczone profile\",\"readOnlyVersion\":\"Wersja {label} (tylko do odczytu)\",\"usedBy\":\"Panele używające profilu: {panels}.\",\"yamlLines\":\"YAML profilu · liczba wierszy: {count}\",\"openFull\":\"Otwórz w pełnym oknie\",\"closeFull\":\"Zamknij pełne okno\",\"grip\":\"Przeciągnij, aby wyświetlić więcej wierszy\",\"deleteVersion\":\"Usuń tę wersję…\",\"checkSection\":\"Sprawdź na panelu\",\"checkOn\":\"Sprawdź na\",\"check\":\"Sprawdź\",\"checkHelp\":\"Panel testuje profil bez zapisywania go ani włączania.\",\"sendSection\":\"Wyślij\",\"saveNothing\":\"Nie ma jeszcze nic do zapisania.\",\"tryOn\":\"Wypróbuj na panelu {panel}\",\"tryOnHelp\":\"Przełącza panel {panel} na ten profil. Pozostałe panele zachowują swoje profile. Poprzedni profil możesz przywrócić w sekcji „Twoje panele”.\",\"tryNeedsSave\":\"Najpierw zapisz profil.\",\"useForType\":\"Używaj na wszystkich panelach typu {type}\",\"useForTypeHelp\":\"Panele z tym sprzętem, które używają profilu dobieranego automatycznie, przełączą się na ten profil. Panele, dla których wybrano profil, zachowają swój profil.\",\"stopForType\":\"Przestań używać na panelach typu {type}\",\"stopForTypeHelp\":\"Te panele wrócą do profilu dobieranego automatycznie.\",\"noType\":\"Otwórz profil, aby używać go na wszystkich panelach z odpowiadającym mu sprzętem.\",\"toolsSub\":\"· co zainstalowano na danym panelu\",\"toolsPanel\":\"Panel\",\"refresh\":\"Odśwież\",\"installedNone\":\"Żaden profil na tym panelu nie jest aktywny ani nie pasuje do jego sprzętu.\",\"installedOffline\":\"Panel {panel} jest offline.\",\"installedReading\":\"Odczytywanie danych panelu {panel}…\",\"chipRunning\":\"Aktywny\",\"chipSwitching\":\"Trwa przełączanie\",\"chipLastRunning\":\"Ostatnio zgłoszony jako aktywny\",\"chipLastSwitching\":\"Przełączanie według ostatniego odczytu\",\"rowAuto\":\"wybrany automatycznie dla tego sprzętu\",\"rowPinned\":\"wybrany dla tego panelu\",\"rowMatches\":\"pasuje do tego sprzętu\",\"copyToLibrary\":\"Skopiuj do biblioteki\",\"useThis\":\"Użyj tego profilu\",\"matchedOn\":\"Dopasowanie według następujących danych: {predicates}\",\"matchPredicate\":\"{field}: {actual} (reguła: {operator} „{value}”)\",\"matchProductName\":\"nazwa produktu\",\"matchModel\":\"model\",\"matchDevice\":\"urządzenie\",\"matchEquals\":\"jest równe\",\"matchStartsWith\":\"zaczyna się od\",\"matchContains\":\"zawiera\",\"panelFacts\":\"Panel zgłasza nazwę produktu {product}, model {model} i urządzenie {device}. Te dane służą do dopasowania dostarczonych profili.\",\"lastReply\":\"Ostatnia odpowiedź panelu\",\"recoveryTitle\":\"Odzyskiwanie\",\"recoverySub\":\"· gdy profil panelu sprawia problemy\",\"recoveryFor\":\"Dotyczy panelu {panel}, wybranego w polu „Sprawdź na” i w sekcji „Narzędzia panelu”. Każda czynność może spowodować ponowne uruchomienie aplikacji panelu.\",\"goAutomatic\":\"Wróć do automatycznego wyboru\",\"rollBackLast\":\"Przywróć ostatni działający profil\",\"previousVersions\":\"Poprzednie wersje\",\"openInEditor\":\"Otwórz w edytorze\",\"previousHelp\":\"Otwiera wersję w sekcji „Edytuj profil” jako nowy, niezapisany profil. Do czasu zapisania profilu nic się nie zmieni.\",\"openedCopy\":\"Otwarto jako nowy, niezapisany profil. Do czasu zapisania profilu nic się nie zmieni.\",\"runsProfile\":\"Aktywny profil: {profile}\",\"lastRanProfile\":\"Ostatni profil zgłoszony jako aktywny: {profile}\",\"rowSelected\":\"wybrany dla tego panelu, jeszcze nieaktywny\",\"chooseTypeHelp\":\"Wybierz sprzęt, dla którego przeznaczony jest ten własny profil.\"}"),
		backups: {
			reclaimPending: "Oczekiwanie na czyszczenie kopii zapasowych na panelu.",
			reclaimCompleted: "Zakończono czyszczenie kopii zapasowych na panelu.",
			reclaimRetained: "Lokalne pliki kopii zapasowych pozostawiono na panelu.",
			reclaimFailed: "Nie udało się ukończyć czyszczenia kopii zapasowych na panelu.",
			reclaimBytes: "Zwolniono {size} na panelu.",
			reclaimBusy: "Panel jest zajęty.",
			reclaimOffline: "Panel jest offline.",
			reclaimUnsupported: "Ta wersja aplikacji panelu nie obsługuje czyszczenia.",
			reclaimChanged: "Lokalna kopia zapasowa zmieniła się przed czyszczeniem.",
			reclaimLocalRecovery: "Panel nadal potrzebuje lokalnej kopii do odzyskiwania.",
			reclaimAmbiguous: "Nie udało się zweryfikować lokalnej kopii zapasowej.",
			reclaimDeleteFailed: "Panel nie mógł usunąć lokalnej kopii zapasowej.",
			reclaimCentralUnavailable: "Nie udało się zweryfikować kopii do odzyskiwania w Home Assistant.",
			reclaimExpired: "Żądanie czyszczenia wygasło.",
			reclaimReadOnly: "Pamięć panelu jest tylko do odczytu.",
			reclaimTransferFailed: "Nie udało się skopiować lokalnej kopii zapasowej do Home Assistant.",
			recoveryFiles: "Pliki do ręcznego odzyskiwania",
			recoveryFilesHelp: "Pobierz plik SQLite do ręcznego odzyskiwania.",
			backupPinned: "Ta kopia zapasowa jest nadal potrzebna do czyszczenia kopii zapasowych na panelu.",
			intro: "Panel Assistant zapisuje kopię ustawień każdego panelu codziennie, przy każdej zmianie ustawień i przed każdą aktualizacją aplikacji. Przywracanie pozwala wrócić do wcześniejszego stanu panelu. Nowy panel można skonfigurować na podstawie kopii zapasowej starego panelu.",
			loading: "Wczytywanie kopii zapasowych…",
			loadFailed: "Nie udało się wczytać kopii zapasowych.",
			noPanels: "Nie dodano jeszcze żadnych paneli.",
			removed: "Usunięto",
			removedPanelName: "{panel} (usunięto)",
			lastBackup: "Ostatnia kopia zapasowa {time} · {reason}",
			noBackups: "Brak kopii zapasowych",
			automaticBackupsUnavailable: "Automatyczne kopie zapasowe wymagają połączonej aplikacji panelu, która może tworzyć kopie bez zatwierdzenia. Opcja „Utwórz kopię teraz” może wymagać zatwierdzenia na panelu.",
			whenBackedUp: "Pierwsza kopia zapasowa powstanie podczas następnej codziennej kontroli. Aby utworzyć ją od razu, wybierz „Utwórz kopię teraz”.",
			checkStored: "Ostatnia kontrola {time}: ustawienia się zmieniły, więc zapisano kopię zapasową",
			checkUnchanged: "Ostatnia kontrola {time}: nic się nie zmieniło",
			checkFailed: "Ostatnia kontrola {time}: nie udało się utworzyć kopii zapasowej panelu",
			notChecked: "Jeszcze nie sprawdzono",
			spaceUsed: "Kopie zapasowe tego panelu zajmują {size}",
			removedNote: "Panel usunięto z Home Assistant {removed}. Jego kopie zapasowe zostaną usunięte {due}. Do tego czasu można użyć jednej z nich do przywrócenia ustawień na nowym panelu.",
			triggerScheduled: "Codzienna kopia zapasowa",
			triggerChange: "Zmiana ustawień",
			triggerBeforeUpdate: "Przed aktualizacją aplikacji",
			triggerBeforeRestore: "Przed przywróceniem",
			triggerManual: "Kopia zapasowa na żądanie",
			backupsOne: "1 zapisana kopia zapasowa",
			backupsMany: "Liczba zapisanych kopii zapasowych: {count}",
			appBuild: "kompilacja aplikacji {build}",
			backUpNow: "Utwórz kopię teraz",
			backingUp: "Tworzenie kopii zapasowej…",
			backedUp: "Utworzono kopię zapasową.",
			backUpFailed: "Nie udało się utworzyć kopii zapasowej panelu. Panel musi mieć połączenie z Home Assistant.",
			download: "Pobierz",
			downloadFailed: "Nie udało się pobrać kopii zapasowej.",
			restore: "Przywróć…",
			delete: "Usuń",
			deleteConfirm: "Usunąć kopię zapasową z {time}? Tej operacji nie można cofnąć.",
			deleted: "Usunięto kopię zapasową.",
			deleteFailed: "Nie udało się usunąć kopii zapasowej.",
			notKept: "Ta kopia zapasowa nie jest już dostępna.",
			fromAnother: "Przywróć z kopii innego panelu",
			fromAnotherHelp: "Jeśli ten panel zastępuje inny, użyj kopii zapasowej starego panelu.",
			chooseBackup: "Wybierz kopię zapasową",
			restoreTitle: "Przywrócić panel {panel} z jego kopii zapasowej z {time}?",
			restoreTitleOther: "Przywrócić panel {panel} z kopii zapasowej panelu {source} z {time}?",
			previewing: "Sprawdzanie, co ta kopia zapasowa zmieniłaby na panelu {panel}…",
			previewNoSummary: "Panel nie podał podsumowania zmian, które zostałyby wprowadzone.",
			previewSettings: "Liczba ustawień do przywrócenia: {count}",
			previewProfiles: "Liczba profili panelu do przywrócenia: {count}",
			previewWakeWords: "Liczba słów aktywujących do przywrócenia: {count}",
			previewCompanion: "Przywrócona zostałaby sesja logowania w aplikacji Home Assistant Companion.",
			previewSkipped: "Pominięto elementy, które nie dotyczą tego panelu: {items}",
			previewRestart: "Aby zakończyć przywracanie, panel uruchomi się ponownie.",
			previewStateUnavailable: "Nie udało się odczytać części zapisanego stanu z tej kopii zapasowej. Odpowiadające jej dane na panelu pozostaną bez zmian.",
			restoreSafety: "Przed przywróceniem Panel Assistant zapisze kopię zapasową bieżącego stanu panelu {panel}, aby umożliwić cofnięcie przywracania.",
			restoreNow: "Przywróć teraz",
			cancel: "Anuluj",
			close: "Zamknij",
			restoring: "Tworzenie kopii zapasowej panelu {panel}, a następnie przywracanie…",
			restoreStarted: "Trwa przywracanie kopii zapasowej na panelu {panel}.",
			restoreNotBackedUp: "Nie udało się najpierw utworzyć kopii zapasowej panelu, dlatego niczego nie przywrócono.",
			restoreRefused: "Panel nie przywrócił kopii zapasowej: {reason}",
			restoreFailed: "Nie udało się rozpocząć przywracania. Nic się nie zmieniło.",
			notConnected: "Panel musi mieć połączenie z Panel Assistant, aby można było go przywrócić. Nic się nie zmieniło.",
			panelBusy: "Panel jest zajęty inną operacją, na przykład aktualizacją. Nic się nie zmieniło. Spróbuj ponownie po zakończeniu tej operacji.",
			previewFailed: "Panel nie mógł wyświetlić podglądu przywracania z tej kopii, więc nic się nie zmieniło. Panel musi mieć połączenie z Home Assistant."
		},
		overview: {
			empty: "Żaden panel nie jest jeszcze połączony z Home Assistant.",
			summaryPanels: "Panele: {count}",
			summaryPanelsOne: "{count} panel",
			summaryOnline: "Online: {count}",
			summaryAttention: "Wymagają uwagi: {count}",
			summaryAttentionOne: "{count} wymaga uwagi",
			summaryRestarting: "W trakcie ponownego uruchamiania: {count}",
			summaryOffline: "Offline: {count}",
			statusOnline: "Online",
			statusConnected: "Połączony",
			statusAttention: "Wymaga uwagi",
			statusOffline: "Offline",
			statusNotLoaded: "Niewczytany",
			statusRestarting: "Ponowne uruchamianie",
			status_another_home_assistant: "Zalogowany do innej instancji Home Assistant",
			status_cannot_reach_home_assistant: "Nie może połączyć się z Home Assistant",
			status_certificate_untrusted: "Nie ufa certyfikatowi Home Assistant",
			status_not_signed_in: "Niezalogowany do Home Assistant",
			restart_update: "Aktualizowanie · panel będzie dostępny za około minutę",
			restart_settings: "Stosowanie ustawień · panel będzie wkrótce dostępny",
			restart_recovery: "Przywracanie · panel będzie wkrótce dostępny",
			restart_reboot: "Ponowne uruchamianie · panel będzie dostępny za około minutę",
			repairOpen: "W sekcji Problemy jest otwarte zgłoszenie dotyczące tego panelu",
			moreRepairs: "{text} (+{count})",
			fix: "Napraw",
			app: "Aplikacja",
			update: "aktualizacja {version}",
			updateOpen: "Otwórz tę aktualizację, aby ją zainstalować",
			address: "Adres",
			up: "Czas pracy",
			lastSeen: "Ostatnio widziany",
			ago: "{time} temu",
			cpu: "CPU",
			memory: "Pamięć",
			soc: "SoC",
			wifi: "Wi-Fi",
			screen: "Ekran",
			brightness: "Jasność",
			off: "wył.",
			dashboard: "Pulpit",
			dashboardTitle: "Wyświetla pulpit lub wczytuje go ponownie, jeśli jest już wyświetlany",
			identify: "Zidentyfikuj",
			identifying: "Identyfikowanie…",
			view: "Podgląd i sterowanie",
			viewOnly: "Podgląd",
			reboot: "Uruchom ponownie",
			rebootNow: "Uruchom ponownie teraz",
			cancel: "Anuluj",
			failed: "Nie udało się połączyć z panelem {panel}. Nic się nie zmieniło.",
			whyOffline: "Sterowanie będzie dostępne, gdy panel połączy się ponownie.",
			whyRestarting: "Sterowanie będzie dostępne, gdy panel znów zacznie działać.",
			whyNoSession: "Sterowanie będzie dostępne, gdy panel połączy się z Panel Assistant.",
			refresh: "↻ Odśwież",
			close: "Zamknij",
			back: "← Wstecz",
			launcher: "Ekran główny",
			androidSettings: "Ustawienia Androida",
			capturing: "Tworzenie zrzutu ekranu…",
			tapHint: "Kliknij obraz, aby stuknąć w odpowiednie miejsce na panelu.",
			viewOnlyHint: "Ten panel może wyświetlać obraz ekranu, ale nie przyjmuje zdalnych stuknięć.",
			shotFailed: "Panel nie przesłał zrzutu ekranu. Spróbuj użyć przycisku Odśwież.",
			sendingTap: "Wysyłanie stuknięcia…",
			tapDone: "Wysłano stuknięcie. Zrzut ekranu został zaktualizowany.",
			tapUnknown: "Wynik stuknięcia jest nieznany. Trwa tworzenie zrzutu ekranu…",
			tapUnknownDone: "Wynik stuknięcia jest nieznany. Tak teraz wygląda ekran panelu.",
			sending: "Wysyłanie…",
			sentShort: "Wysłano.",
			sent: "Wysłano. Trwa tworzenie zrzutu ekranu…",
			sentDone: "Wysłano. Zrzut ekranu został zaktualizowany.",
			commandFailed: "Panel nie wykonał polecenia. Nic się nie zmieniło."
		}
	},
	"pt-BR": {
		sidebar: {
			reportOpen: "Enviar ao desenvolvedor",
			reportDisclosure: "Ao enviar o relatório, você compartilha com o desenvolvedor os dados do painel e quaisquer avisos recentes do painel que estejam disponíveis, por meio de um serviço privado de suporte.",
			reportPreview: "Prévia do relatório",
			reportCopy: "Copiar relatório",
			reportReference: "Referência do relatório",
			reportCopyReference: "Copiar referência",
			reportClose: "Fechar",
			reportSend: "Enviar",
			reportLoading: "Preparando o relatório…",
			reportSending: "Enviando o relatório…",
			reportSent: "Relatório enviado.",
			reportRefresh: "O relatório não está mais disponível. Feche e reabra esta janela para atualizá-lo.",
			reportLoadFailed: "Não foi possível preparar o relatório. Feche e reabra esta janela para tentar novamente.",
			reportSendFailed: "Não foi possível enviar o relatório. Selecione “Enviar” para tentar novamente.",
			reportCopied: "Copiado para a área de transferência.",
			reportSelected: "O texto está selecionado. Use o comando de copiar do seu dispositivo.",
			title: "Panel Assistant",
			versionLabel: "{version} compilação {build}",
			menu: "Abrir navegação",
			choosePanel: "Painel",
			more: "Mais opções",
			addPanel: "Adicionar painel",
			integrationSettings: "Configurações da integração",
			device: "Dispositivo deste painel no Home Assistant",
			showDevice: "Mostrar dispositivo",
			github: "GitHub",
			unreachable: "inacessível",
			connectionDetails: "Detalhes da conexão",
			connectionPoll: "Última verificação de funcionamento bem-sucedida: {time} ({age}).",
			connectionNoPoll: "Nenhuma verificação de funcionamento bem-sucedida foi registrada.",
			connectionSessionUp: "O painel tem uma sessão ativa com o Home Assistant.",
			connectionSessionDown: "O painel não tem uma sessão ativa com o Home Assistant.",
			connectionAttempt: "O Home Assistant tentou acessar {address}: {outcome}.",
			connectionNoAttempt: "Nenhuma verificação direta de funcionamento foi registrada para o endereço atual.",
			connectionSeconds: "há {count} s",
			connectionMinutes: "há {count} min",
			connectionHours: "há {count} h",
			connectionDays: "há {count} d",
			connectionTimeout: "o tempo limite da verificação de funcionamento foi excedido",
			connectionRefused: "a conexão foi recusada",
			connectionTls: "a conexão segura falhou",
			connectionDns: "não foi possível resolver o endereço",
			connectionInvalid: "a verificação de funcionamento recebeu uma resposta inválida",
			connectionIdentity: "o dispositivo que respondeu não corresponde a este painel",
			connectionFailed: "a verificação de funcionamento falhou",
			connectionAnswered: "o painel respondeu à verificação de funcionamento",
			restarting: "Reiniciando ({reason})",
			restartingNext: "Este painel voltará automaticamente. Não é necessário atualizar a página.",
			not_loaded: "não carregado",
			opening: "Abrindo {panel}…",
			loadingHint: "Só um momento",
			empty: "Ainda não há painéis vinculados.",
			failed: "Não foi possível abrir o painel. Uma nova tentativa será feita em breve.",
			admin: "Um administrador precisa abrir esta página.",
			unreachableBody: "O Home Assistant não consegue acessar este painel no momento.",
			notLoadedBody: "Este painel não está carregado no Home Assistant.",
			closed: "Este painel foi fechado.",
			frameTitle: "Interface do painel",
			picklesStory: "Pickles, o panda, escapou e está fazendo uma bagunça. Ele é lento e teimoso, então trazê-lo de volta pode levar um tempinho.",
			unreachableNext: "Verifique se o painel está ligado e conectado à sua rede.",
			notLoadedNext: "Abra Configurações da integração para verificar a conexão deste painel.",
			failedNext: "Aguarde um momento enquanto tentamos novamente ou escolha outro painel.",
			closedNext: "Escolha outro painel ou aguarde a reconexão deste painel.",
			pillOpening: "Abrindo",
			pillUnreachable: "Inacessível",
			pillNotLoaded: "Não carregado",
			pillRetrying: "Tentando novamente",
			pillClosed: "Fechado"
		},
		updateIndicator: {
			updateStatus: "Atualizações do Panel Assistant",
			updatePrereleaseOn: "As versões preliminares estão ativadas.",
			updatePrereleaseOff: "As versões preliminares estão desativadas.",
			updatePrereleaseDisabled: "Em Entidades desativadas, na página do dispositivo HACS, abra Versão preliminar. Nas configurações da entidade, ligue a opção Ativada e selecione Atualizar. Quando o interruptor Versão preliminar aparecer, ligue-o.",
			updatePrereleaseUnknown: "O status das versões preliminares está indisponível.",
			updateOpenStore: "Abrir configurações da loja",
			updateOpenHacsDevice: "Abrir dispositivo HACS",
			updateAvailable: "Panel Assistant {version} está disponível",
			updateInstalling: "Instalando o Panel Assistant {version}…",
			updateCurrent: "Você tem a versão {version}.",
			updateNotes: "Notas da versão",
			updateInstall: "Instalar…",
			updateRestartTitle: "Reinicie o Home Assistant para concluir a atualização",
			updateRestartDetail: "A versão {installed} está instalada. A versão {loaded} continuará em execução até o Home Assistant reiniciar.",
			updateRestart: "Reiniciar…",
			updateRestartConfirm: "Reiniciar o Home Assistant agora? Ele ficará indisponível durante a reinicialização.",
			updateRestartNow: "Reiniciar",
			updateCancel: "Cancelar",
			updateRestartFailed: "O Home Assistant não reiniciou: {error}"
		},
		haInstall: {
			title: "Instalar Panel Assistant em um painel",
			introduction: "Conecte o painel a este computador com um cabo USB. Uma nova janela encontrará o painel e instalará o aplicativo.",
			release: "Versão",
			loading: "Carregando versões…",
			catalogError: "Não foi possível carregar a lista de versões.",
			empty: "Ainda não há versões disponíveis. Tente novamente mais tarde.",
			choose: "Versão recomendada",
			otherVersions: "Escolher outra versão",
			testing: "versão de teste",
			devBuild: "dev",
			retry: "Tentar novamente",
			start: "Continuar",
			cancel: "Cancelar",
			ready: "",
			unavailable: "O instalador não está disponível. Atualize o Panel Assistant e tente novamente.",
			admin: "Peça a um administrador do Home Assistant para instalar os painéis.",
			waiting: "Continue na nova janela.",
			preparing: "Preparando o aplicativo…",
			downloading: "Preparando o aplicativo…",
			verifying: "Preparando o aplicativo…",
			verified: "Continue na nova janela.",
			installed: "O Panel Assistant está instalado. Termine de configurar o painel na janela que você abriu para a instalação, depois feche esta aba.",
			cancelled: "Cancelado.",
			popup_blocked: "Seu navegador bloqueou a nova janela. Permita pop-ups nesta página e pressione Continuar.",
			invalid_request: "Escolha uma versão primeiro.",
			failed: "Não deu certo. Pressione Continuar para tentar novamente."
		},
		installer: {
			title: "Configure seu painel",
			preparing: "Preparando o aplicativo…",
			preparingSlow: "Ainda estamos preparando o aplicativo. Mantenha a aba do Home Assistant aberta.",
			connectHeading: "Conecte seu painel",
			connectBody: "Conecte o painel a este computador com um cabo USB e pressione Encontrar meu painel.",
			usbDebugging: "A depuração USB deve estar ativada nas configurações de desenvolvedor do painel.",
			usbDebuggingHelp: "Como ativar",
			connect: "Encontrar meu painel",
			allowHeading: "Permita este computador",
			allowBody: "No painel, marque “Sempre permitir a partir deste computador” e toque em Permitir, para que o Panel Assistant possa atualizá-lo depois sem o cabo.",
			checkingPanel: "Verificando seu painel…",
			confirmHeading: "Pronto para instalar",
			confirmBody: "Isso instala o aplicativo e o torna a tela inicial do seu painel. O Panel Assistant não remove nem desativa seus outros aplicativos.",
			install: "Instalar",
			restartedDifferentVersion: "Uma tentativa anterior de instalação usou uma versão diferente. Essa tentativa foi deixada de lado.",
			alreadyInstalledHeading: "Já instalado",
			alreadyInstalledBody: "Esta versão já está no seu painel. Continue para concluir a configuração; nada é copiado ou reinstalado.",
			continueSetup: "Continuar",
			progressHeading: "Instalando",
			stepCopying: "Copiando o aplicativo para seu painel…",
			stepFinishingCopy: "Concluindo a cópia…",
			stepInstalling: "Instalando…",
			stepStarting: "Iniciando o aplicativo…",
			stepPermissions: "Concedendo ao aplicativo o que ele precisa para funcionar…",
			stepOpening: "Abrindo a configuração do seu painel…",
			stepWebView: "Atualizando o mecanismo do navegador do painel…",
			stepWebViewUpdated: "O mecanismo do navegador do painel está atualizado.",
			stepWebViewKept: "O mecanismo do navegador do painel foi mantido como estava.",
			keepConnected: "Mantenha o cabo conectado até terminar.",
			doneHeading: "Instalado",
			doneOpening: "Levando você à configuração do seu painel…",
			doneManual: "Conclua a configuração na tela do painel.",
			openSetup: "Abrir configuração do painel",
			errorHeading: "Não deu certo",
			tryAgain: "Tentar novamente",
			backToHa: "Voltar ao Home Assistant",
			details: "Detalhes para suporte",
			unsupported: "Este navegador não consegue se comunicar com dispositivos USB. Abra esta página no Chrome ou no Edge em um computador.",
			handoffFailure: "Não foi possível obter o aplicativo do Home Assistant. Volte ao Home Assistant e recomece.",
			noSelection: "Nenhum painel foi escolhido. Pressione Encontrar meu painel e selecione-o na lista ou tente outro cabo: alguns cabos alimentam o painel, mas não transmitem dados.",
			connectionTimeout: "O painel não respondeu. Verifique se o cabo está bem conectado ou troque-o: um cabo pode alimentar o painel e ainda assim não transmitir dados.",
			disconnected: "O painel foi desconectado. Conecte-o novamente, aguarde a inicialização e pressione Tentar novamente.",
			cancelled: "Cancelado.",
			pageClosed: "A página foi fechada.",
			progress: "Progresso",
			installProgress: "Progresso da instalação",
			licenses: "Licenças de terceiros",
			doneAnotherHomeAssistant: "Este painel está atualmente com sessão iniciada em outro Home Assistant. Troque o Home Assistant e faça login no painel para conectá-lo aqui.",
			reconnectedHeading: "O Panel Assistant alcança este painel de novo",
			reconnectedBody: "Este painel já tem o app, então nada foi instalado. O Home Assistant agora pode atualizá-lo pela sua rede."
		},
		errors: {
			installErrorGeneric: "Algo deu errado. Mantenha o painel conectado e pressione Tentar novamente.",
			installErrorUsbBusy: "Outro aplicativo está usando a conexão USB. Feche os outros aplicativos que usam a conexão USB do painel e pressione Tentar novamente.",
			installErrorBusy: "O painel está ocupado com outra instalação. Aguarde um minuto e tente novamente.",
			installErrorStorage: "Este navegador não conseguiu salvar o progresso. Permita que este site armazene dados e tente novamente.",
			installErrorTarget: "Outro painel foi conectado. Conecte o mesmo painel e tente novamente.",
			installErrorArtifact: "Não foi possível verificar o download do aplicativo. Volte ao Home Assistant e recomece.",
			installErrorNotClean: "Este painel já tem o aplicativo. Atualize-o pelo Home Assistant.",
			installErrorIncompatible: "Este painel não consegue executar esta versão do aplicativo.",
			installErrorConnection: "A conexão com o painel caiu. Mantenha-o conectado e pressione Tentar novamente.",
			installErrorHealth: "O aplicativo está instalado, mas ainda não iniciou. Aguarde um momento e tente novamente.",
			installErrorPermissions: "O aplicativo está instalado, mas não foi possível confirmar as permissões dele. Tentar de novo é seguro: mantenha o painel conectado e pressione Tentar novamente."
		},
		journey: {
			version: "Versão",
			connect: "Conectar",
			install: "Instalar",
			setup: "Configurar"
		},
		sidebarReason: {
			update: "atualização",
			settings: "configurações",
			recovery: "recuperação",
			reboot: "reinicialização"
		},
		support: {
			stopped: "Interrompido",
			cause: "Causa",
			failedCheck: "Verificação com falha",
			error: "Erro",
			release: "Versão",
			panel: "Painel",
			copied: "Copiado",
			savedProgress: "Progresso salvo",
			earlierCopy: "Cópia anterior",
			stagedCopy: "Cópia preparada",
			setAside: "Deixado de lado",
			alreadyInstalled: "Já instalado",
			permissions: "Permissões",
			setupAddress: "Endereço de configuração",
			setupHandover: "Transferência da configuração",
			displaySizing: "Escala de exibição e tamanho do texto",
			networkAdb: "ADB pela rede",
			copiedDetail: "{bytes} bytes enviados; aguardando a confirmação do painel",
			none: "nenhum",
			setupMissing: "não encontrado; a configuração continua no painel",
			webview: "WebView"
		},
		allPanels: {
			menu: "Menu",
			allPanels: "Todos os painéis",
			panelsGroup: "Painéis",
			tabOverview: "Visão geral",
			tabSettings: "Configurações",
			tabLogs: "Logs",
			logsCard: "Logs dos painéis",
			logsCardHelp: "Um único destino e um único nível de log para todos os painéis, inclusive os adicionados depois. Quando o destino está definido como “Desativado”, a aba “Logs” exibe linhas em tempo real apenas enquanto está aberta.",
			logsHelp: "Sobre os logs dos painéis",
			close: "Fechar",
			descDestination: "Destino dos logs enviados por todos os painéis.",
			descHost: "Nome ou endereço do servidor syslog ou URL HTTP completo.",
			descPort: "Porta syslog nesse servidor.",
			descAlso: "Manter uma cópia também no Home Assistant.",
			descAppLevel: "Menor nível de gravidade das mensagens do aplicativo enviadas.",
			descSystemLevel: "Menor nível de gravidade das mensagens do Android enviadas.",
			destination: "Destino",
			destinationOff: "Desativado",
			destinationHomeAssistant: "Log do Home Assistant",
			destinationUdp: "Syslog (UDP)",
			destinationTcp: "Syslog (TCP)",
			destinationHttp: "HTTP",
			destinationSaved: "{endpoint} ({protocol}), salvo em {panel}",
			host: "Host ou URL HTTP",
			port: "Porta",
			alsoHomeAssistant: "Gravar também no log do Home Assistant",
			appLevel: "Nível de log do aplicativo",
			systemLevel: "Nível de log do sistema",
			levelOff: "Desativado",
			levelVerbose: "Detalhado",
			levelDebug: "Depuração",
			levelInfo: "Informação",
			levelWarning: "Aviso",
			levelError: "Erro",
			levelFatal: "Fatal",
			saving: "Salvando…",
			saved: "Salvo. Os painéis que enviam logs se reconectam para aplicar a nova configuração.",
			errorHost: "Informe um host ou uma URL HTTP.",
			errorSaved: "Esse destino salvo não está mais disponível. Escolha outro.",
			errorInvalid: "Verifique o host, a URL e a porta.",
			errorFailed: "O Panel Assistant não salvou a configuração. Tente novamente.",
			filterPanel: "Painel",
			filterSource: "Origem",
			filterPriority: "Nível mínimo",
			sourceAll: "Todas as origens",
			sourceApp: "Aplicativo",
			sourceSystem: "Sistema",
			sourceConsole: "Console do navegador",
			logsOff: "Quando o destino dos logs está definido como “Desativado”, esta aba exibe linhas em tempo real apenas enquanto está aberta. Escolha um destino em “Configurações” para salvar essas linhas.",
			logsNotConnected: "{panel} não está conectado, por isso não envia logs agora.",
			logsNotOffered: "{panel} executa um aplicativo que não envia seus logs ao Panel Assistant.",
			openSettings: "Alterar nas Configurações",
			logsHint: "Linhas que o Panel Assistant recebeu de cada painel desde que o Home Assistant foi iniciado, com as mais recentes primeiro, até 500 por painel. Elas não são salvas.",
			logsEmpty: "Ainda não há linhas de log. Novas linhas aparecem aqui conforme os painéis as enviam.",
			tabEntities: "Filtro de entidades",
			tabProfiles: "Perfis",
			tabBackups: "Backups",
			pause: "Pausar",
			resume: "Retomar",
			clear: "Limpar",
			follow: "Acompanhar novas linhas",
			filterText: "Filtrar linhas",
			searchCard: "Painéis conhecidos por outros aplicativos",
			searchLabel: "Procurar após o início do Home Assistant",
			descSearch: "Uma única vez, 15 minutos após o início do Home Assistant e apenas enquanto ele está ocioso, o Panel Assistant verifica os dispositivos conhecidos pelo Fully Kiosk, Shelly, ESPHome e pelo aplicativo Home Assistant Companion e apresenta os painéis encontrados entre eles em Descobertos. Endereços já adicionados não são contatados. Abrir Adicionar integração sempre faz essa busca.",
			searchSaved: "Salvo.",
			descriptions: "Descrições",
			gesturesCard: "Gestos",
			gestureAbout: "Sobre {gesture}",
			gestureNothing: "Nenhuma ação",
			gestureAdd: "Adicionar um gesto",
			gestureAddDesc: "Edges, two fingers, held corners and the wave. One-finger swipes and taps stay with the dashboard's cards. Fixed on every panel: bottom edge swipe up (navigation bar), seven taps top-left (unlock) and touch to wake.",
			gestureChoose: "Escolher…",
			gestureRunsInHa: "A ação é executada no Home Assistant com o nome e a Área deste painel.",
			gestureHelpHa: "Os scripts, as automações, as ações de Área e o evento de gesto são executados no Home Assistant com o nome do painel, sua Área e o gesto. Assim, a mesma opção funciona em todos os cômodos.",
			gestureDiffers: "Diferente",
			gestureDiffersLine: "{panel}: {action}.",
			gestureReset: "Redefinir",
			gestureResetLabel: "Redefinir {gesture} em {panel} para o valor de “Todos os painéis”",
			gestureSaved: "Salvo. Os painéis conectados aplicam o ajuste agora e os demais na próxima conexão.",
			gestureResetDone: "Redefinido. O painel voltou a usar o ajuste de “Todos os painéis”.",
			gestureErrorPanel: "O painel está desconectado, então não é possível redefinir seu ajuste agora.",
			gestureErrorRefused: "O painel não redefiniu seu ajuste. Tente novamente.",
			gestureTriggerEdgeTop: "Deslize para baixo a partir da borda superior",
			gestureDescEdgeTop: "Comece a uma distância de até 24 dp da borda superior e deslize para baixo.",
			gestureTriggerEdgeLeft: "Deslize para dentro a partir da borda esquerda",
			gestureDescEdgeLeft: "Deslize um dedo a partir da borda esquerda.",
			gestureTriggerEdgeRight: "Deslize para dentro a partir da borda direita",
			gestureDescEdgeRight: "Deslize um dedo a partir da borda direita.",
			gestureTriggerTwoLeft: "Deslize para a esquerda com dois dedos",
			gestureDescTwoLeft: "Em qualquer ponto do dashboard.",
			gestureTriggerTwoRight: "Deslize para a direita com dois dedos",
			gestureDescTwoRight: "Em qualquer ponto do dashboard.",
			gestureTriggerTwoUp: "Deslize para cima com dois dedos",
			gestureDescTwoUp: "Em qualquer ponto do dashboard.",
			gestureTriggerTwoDown: "Deslize para baixo com dois dedos",
			gestureDescTwoDown: "Em qualquer ponto do dashboard.",
			gestureTriggerTwoDoubleTap: "Toque duas vezes com dois dedos",
			gestureDescTwoDoubleTap: "Em qualquer ponto do dashboard.",
			gestureTriggerHoldTopLeft: "Mantenha pressionado o canto superior esquerdo",
			gestureDescHoldTopLeft: "Cerca de um segundo. Sete toques rápidos nesse ponto ainda desbloqueiam o dashboard.",
			gestureTriggerHoldTopRight: "Mantenha pressionado o canto superior direito",
			gestureDescHoldTopRight: "Cerca de um segundo.",
			gestureTriggerHoldBottomLeft: "Mantenha pressionado o canto inferior esquerdo",
			gestureDescHoldBottomLeft: "Cerca de um segundo.",
			gestureTriggerHoldBottomRight: "Mantenha pressionado o canto inferior direito",
			gestureDescHoldBottomRight: "Cerca de um segundo.",
			gestureTriggerWave: "Passe a mão com a tela apagada",
			gestureDescWave: "Passe a mão na frente do painel enquanto a tela estiver apagada. Apenas em painéis com sensor de proximidade.",
			gestureGroupNavigation: "Navegação",
			gestureGroupDashboards: "Dashboards",
			gestureGroupScreen: "Tela",
			gestureGroupPanel: "Painel",
			gestureGroupCameras: "Câmeras",
			gestureGroupAssist: "Assist",
			gestureGroupScripts: "Scripts",
			gestureGroupAutomations: "Automações",
			gestureGroupArea: "Área deste painel",
			gestureGroupHomeAssistant: "Home Assistant",
			gestureGroupMedia: "Mídia",
			gestureTargetDashboards: "Abrir {name}",
			gestureTargetCameras: "Mostrar {name}",
			gestureTargetScripts: "Executar {name}",
			gestureTargetAutomations: "Acionar {name}",
			gestureActionBack: "Voltar",
			gestureActionNextView: "Próxima visualização",
			gestureActionPreviousView: "Visualização anterior",
			gestureActionDefaultDashboard: "Dashboard padrão",
			gestureActionReload: "Recarregar a página",
			gestureActionSearch: "Busca rápida",
			gestureActionWake: "Acender a tela",
			gestureActionScreenOff: "Apagar a tela",
			gestureActionScreensaver: "Iniciar ou parar o protetor de tela",
			gestureActionBrightnessUp: "Aumentar o brilho",
			gestureActionBrightnessDown: "Diminuir o brilho",
			gestureActionNavbar: "Mostrar a barra de navegação",
			gestureActionSettings: "Abrir as configurações do painel",
			gestureActionLauncher: "Inicializador de apps",
			gestureActionLock: "Bloquear ou desbloquear o dashboard",
			gestureActionGuide: "Mostrar o guia de gestos",
			gestureActionAssist: "Iniciar o Assist",
			gestureActionAssistStop: "Parar o Assist",
			gestureActionAreaLightsOff: "Apagar as luzes desta Área",
			gestureActionAreaLightsOn: "Acender as luzes desta Área",
			gestureActionEvent: "Enviar um evento de gesto",
			gestureActionPlayPause: "Reproduzir ou pausar a mídia deste painel"
		},
		entityFilter: /* @__PURE__ */ JSON.parse("{\"liveUnavailable\":\"As atualizações em tempo real estão indisponíveis. Os dados exibidos podem estar desatualizados. Recarregue para reconectar.\",\"prototype\":\"Development\",\"notice\":\"v1.1 development. Each manual choice is stored in the authoritative dashboard document immediately. Stored choices do not change panel entity filters. Earlier preview choices are not imported.\",\"about\":\"Sobre as escolhas salvas\",\"details\":\"Detalhes do dashboard\",\"title\":\"Filtro de entidades no servidor\",\"dashboard\":\"Dashboard\",\"findings\":\"Resultados da análise\",\"findingsHelp\":\"“Marcar como revisado” registra a revisão desse tipo de resultado nesta visualização. “Aprovar” salva nos dados do dashboard a lista finita de entidades identificadas pelo seletor. “Restaurar” remove a marcação de revisão e revoga a aprovação desse seletor. Os filtros de entidades dos painéis permanecerão inalterados.\",\"noFindings\":\"Nenhuma constatação nesta análise. Isso não garante que todas as entidades que o dashboard pode ler foram abrangidas.\",\"entities\":\"Entidades\",\"search\":\"Buscar nesta página\",\"entityId\":\"ID da entidade\",\"addPin\":\"Fixar entidade\",\"entitiesHelp\":\"Cada mudança de modo é salva imediatamente. O modo “Automático” desfaz a fixação ou a exclusão. A opção “Fixada” registra a inclusão da entidade, e “Excluída” registra a exclusão. Marque as entidades para alterar várias em uma única edição. As marcações são mantidas ao mudar de página. Você pode fixar o ID de uma entidade conhecida pelo Home Assistant, mesmo que ela não tenha um estado atual. A busca filtra apenas esta página.\",\"noEntities\":\"Nenhuma entidade correspondente.\",\"previous\":\"Anterior\",\"next\":\"Próxima\",\"automatic\":\"Automático\",\"pinned\":\"Fixada\",\"excluded\":\"Excluída\",\"invalidEntity\":\"Digite um ID de entidade em letras minúsculas, como light.kitchen, com até 255 caracteres.\",\"conflict\":\"As escolhas salvas foram alteradas em outro lugar. Recarregue o dashboard antes de escolher uma ação novamente.\",\"unknownDashboard\":\"Este dashboard não está mais disponível. Recarregue a lista de dashboards.\",\"confirmationRequired\":\"Para salvar uma exclusão, é necessária uma análise atual do dashboard. Se o dashboard fizer referência à entidade, também é necessária uma confirmação atual da exclusão. Recarregue antes de tentar novamente.\",\"unavailable\":\"A análise atual do dashboard está indisponível. Não é possível salvar exclusões ou aprovações de seletores. Recarregue para atualizar os dados disponíveis.\",\"invalidEdit\":\"O Panel Assistant recusou o salvamento desta escolha. Revise-a e tente novamente.\",\"failed\":\"O Panel Assistant não conseguiu concluir esta solicitação. Recarregue antes de tentar novamente.\",\"excludeConfirm\":\"O dashboard salvo faz referência a {entity}. Salvar uma exclusão para essa entidade? Os filtros de entidades dos painéis permanecerão inalterados.\",\"loading\":\"Carregando dados salvos do dashboard…\",\"noDashboards\":\"Nenhum dashboard disponível.\",\"saving\":\"Salvando escolha…\",\"saved\":\"Escolha manual salva. Os filtros de entidades dos painéis permanecem inalterados.\",\"configReference\":\"Referência no dashboard\",\"candidate\":\"Candidata\",\"manual\":\"Escolha manual salva\",\"modeFor\":\"Modo de {entity}\",\"page\":\"{first}–{last} de {total}\",\"summary\":\"Referências no dashboard: {static} · Candidatas: {candidates} · Fixações salvas: {pins} · Exclusões salvas: {exclusions}\",\"analyzedAt\":\"Analisado em {time} · revisão {revision}\",\"notAnalyzed\":\"Este dashboard ainda não foi analisado.\",\"findingSource\":\"Visualização: {view} · {source}\",\"findingSize\":\"Quantidade: {size}\",\"findingLimit\":\"Quantidade: {size} · limite: {limit}\",\"reload\":\"Recarregar\",\"snapshotChanged\":\"Os dados do dashboard mudaram durante a navegação entre as páginas. Recarregue antes de continuar.\",\"staleIncarnation\":\"Este dashboard foi substituído. Recarregue antes de escolher uma ação novamente.\",\"unknownEntity\":\"O Home Assistant não conhece este ID de entidade. As opções “Fixada” e “Excluída” exigem um estado atual ou uma entrada no registro de entidades.\",\"storageError\":\"O Panel Assistant não conseguiu confirmar o salvamento. Recarregue para verificar as escolhas salvas.\",\"unauthorized\":\"É necessário ter acesso de administrador. Recarregue após restaurar o acesso.\",\"observed\":\"Observada\",\"refreshed\":\"Dados salvos do dashboard recarregados. Os filtros de entidades dos painéis permanecem inalterados.\",\"findingAcknowledge\":\"Marcar como revisado\",\"findingAccept\":\"Aprovar\",\"findingRestore\":\"Restaurar\",\"findingAcknowledged\":\"Marcado como revisado\",\"findingAccepted\":\"Aprovado\",\"findingStale\":\"Aprovação desatualizada\",\"findingAbsent\":\"Não está mais presente\",\"findingPending\":\"Nenhuma decisão salva\",\"findingAcceptConfirm\":\"Salvar a aprovação das entidades deste seletor ({size}, {source})? Isso altera os dados salvos do dashboard. Os filtros de entidades dos painéis permanecerão inalterados.\",\"findingSaved\":\"Decisão sobre o resultado da análise salva. Os filtros de entidades dos painéis permanecem inalterados.\",\"findingChanged\":\"Este resultado da análise foi alterado ou não está mais disponível. Recarregue antes de escolher uma ação novamente.\",\"findingNotAcceptable\":\"Não é possível aprovar este resultado da análise. Recarregue para revisar a análise atual.\",\"findingConfirmationRequired\":\"A aprovação exige a análise atual do dashboard e a confirmação correspondente. Recarregue antes de tentar novamente.\",\"retiredTitle\":\"Dashboards arquivados\",\"retiredLoad\":\"Carregar catálogo de documentos arquivados\",\"retiredHelp\":\"Consulte as antigas marcações de entidades fixadas. Ao incorporá-las, elas serão adicionadas ao documento atual do mesmo dashboard, e as exclusões atuais terão prioridade. As exclusões arquivadas e as decisões sobre os resultados da análise não serão copiadas. Os filtros de entidades dos painéis permanecerão inalterados.\",\"retiredEmpty\":\"Nenhum documento arquivado.\",\"retiredInspect\":\"Ver fixações\",\"retiredAt\":\"Arquivado em {time} · instância {incarnation}\",\"retiredCounts\":\"Fixações arquivadas: {pins} · Exclusões arquivadas: {exclusions}\",\"retiredNoPins\":\"Este documento arquivado não contém fixações.\",\"retiredAdopt\":\"Incorporar fixações arquivadas\",\"retiredTargetRequired\":\"Selecione o documento atual deste dashboard para incorporar suas fixações arquivadas.\",\"retiredConfirm\":\"Incorporar todas as fixações arquivadas ({pins}) de {dashboard} ({incarnation}) ao documento atual? As exclusões atuais terão prioridade. As exclusões arquivadas e as decisões sobre os resultados da análise não serão copiadas. Os filtros de entidades dos painéis permanecerão inalterados.\",\"retiredSaved\":\"Fixações salvas: {added}. Já fixadas: {already}. Ignoradas por exclusão atual: {skipped}. Os filtros de entidades dos painéis permanecem inalterados.\",\"retiredNotFound\":\"Este documento arquivado não está mais disponível. Recarregue o catálogo de documentos arquivados.\",\"retirementPending\":\"O arquivamento ainda não foi concluído. Ainda não é possível incorporar as fixações. Recarregue quando o arquivamento for concluído.\",\"retiredInvalid\":\"Não foi possível validar este documento arquivado. Não é possível incorporar suas fixações.\",\"retiredAttribution\":\"Escolha anterior: {mode} · {actor} · {time}\",\"activateExclusion\":\"Ativar exclusão\",\"inactiveLabel\":\"Exclusão inativa · {reason} · {time}\",\"inactiveUnknown\":\"Exclusão inativa · detalhes indisponíveis\",\"inactivePanelConflict\":\"Conflito com um painel\",\"inactivePreviouslyServed\":\"Painel já atendido pelo servidor\",\"inactiveUnverifiedImport\":\"A exclusão importada precisa de revisão\",\"inactiveConfirm\":\"Ativar a exclusão inativa de {entity} no dashboard {dashboard}? Motivo original: {reason} · {time}. {impact} A ativação remove qualquer fixação atual dessa entidade. A exclusão será salva como ativa. Os filtros de entidades dos painéis permanecerão inalterados.\",\"inactiveStaticImpact\":\"A configuração atual do dashboard faz referência a esta entidade. A ativação exclui essa referência dos dados salvos do dashboard.\",\"inactiveSaved\":\"Exclusão ativada e salva. Os filtros de entidades dos painéis permanecem inalterados.\",\"inactiveChanged\":\"Esta exclusão inativa foi alterada ou não está mais disponível. Recarregue antes de ativá-la.\",\"inactiveConfirmationRequired\":\"A ativação exige a escolha inativa atual e a confirmação do dashboard. Recarregue antes de tentar novamente.\",\"inactiveCount\":\"Exclusões inativas: {count}\",\"retiredRemove\":\"Remover registro arquivado\",\"retiredRemoveHelp\":\"Remova permanentemente este registro arquivado. O dashboard atual e os filtros de entidades dos painéis permanecerão inalterados.\",\"retiredRemoveConfirm\":\"Remover permanentemente o registro arquivado do dashboard {dashboard} (instância {incarnation})? As marcações de entidades fixadas, as exclusões e as decisões sobre os resultados da análise armazenadas nesse registro serão excluídas. Esta ação não pode ser desfeita. O dashboard atual e os filtros de entidades dos painéis permanecerão inalterados.\",\"retiredRemoved\":\"Registro arquivado removido.\",\"retiredRemovalMarker\":\"Remoção pendente · {actor} · {time}\",\"retiredRemoveRetry\":\"Tentar remover novamente\",\"retiredRemovalPending\":\"A remoção deste registro arquivado está pendente. Recarregue, carregue o catálogo e selecione “Tentar remover novamente”. Não é possível inspecionar nem incorporar as marcações de entidades fixadas.\",\"statusUnavailable\":\"Indisponível\",\"documentTitle\":\"Título do dashboard: {title}\",\"documentKey\":\"Chave do dashboard: {key}\",\"registrationStatus\":\"Registro: {status}\",\"registrationRegistered\":\"Registrado\",\"registrationMissing\":\"Ausente\",\"registrationReplaced\":\"Substituído\",\"observedCount\":\"Observações mantidas: {count}\",\"clearObserved\":\"Limpar observações do aprendizado\",\"clearObservedConfirm\":\"Limpar todas as observações do aprendizado do dashboard {dashboard} ({count})? Os dados brutos de diagnóstico e as escolhas manuais serão mantidos. Esta ação não pode ser desfeita. Os filtros de entidades dos painéis permanecerão inalterados.\",\"observedCleared\":\"As observações do aprendizado foram apagadas. Os dados brutos de diagnóstico e as escolhas manuais foram mantidos. Os filtros de entidades dos painéis permanecem inalterados.\",\"reportDay\":\"Dia de relatório {day}\",\"lastChange\":\"Última alteração do conjunto de entidades do documento: {time} · adicionadas: {added} · removidas: {removed} · {reasons}\",\"discoveryTitle\":\"Como as entidades são encontradas\",\"discoveryHelp\":\"O Panel Assistant encontra as entidades usadas por este dashboard em três fontes. Cada linha mostra quando a fonte correspondente encontrou entidades pela última vez.\",\"discoveryServer\":\"Última leitura da configuração do dashboard: {time}. Total de entidades encontradas: {count}. A configuração é lida quando o dashboard é salvo e pelo menos uma vez por hora.\",\"discoveryServerNever\":\"A configuração do dashboard ainda não foi lida.\",\"discoveryPanel\":\"Relatórios dos painéis: o total de entidades informadas é {count}, com o último relatório em {time}. Entidades incluídas automaticamente no filtro porque um painel precisava delas: {added}. Fora do filtro: {outside}.\",\"discoveryPanelNone\":\"Relatórios dos painéis: nenhum painel enviou um relatório sobre este dashboard nos últimos 30 dias.\",\"discoveryBrowser\":\"Editor do dashboard e navegadores: o total de entidades observadas é {count}, com a última observação em {time}. Desse total, fora do filtro: {outside}.\",\"discoveryBrowserNone\":\"O editor do dashboard e os navegadores não são monitorados. O Panel Assistant não adiciona nenhum script às páginas do Home Assistant, por isso nenhuma entidade é observada durante a edição do dashboard. Salvar o dashboard inicia a leitura da configuração indicada acima.\",\"lastChangeUnavailable\":\"Última alteração do conjunto de entidades do documento: {status}\",\"coverageStatus\":\"Cobertura: {status}\",\"coverageUnqualified\":\"Não qualificada\",\"panelConvergence\":\"Convergência dos painéis: {status}\",\"bulkPin\":\"Fixar selecionadas\",\"bulkAutomatic\":\"Modo automático para selecionadas\",\"bulkExclude\":\"Excluir selecionadas\",\"bulkSelectFirst\":\"Selecione pelo menos uma entidade primeiro.\",\"bulkInactive\":\"Para {count} das entidades selecionadas, há uma exclusão aguardando ativação. Ative cada exclusão na linha correspondente ou desmarque a entidade.\",\"bulkExcludeConfirmOne\":\"Salvar uma exclusão para {count} entidade selecionada? Os filtros de entidades dos painéis permanecerão inalterados.\",\"bulkExcludeConfirmOther\":\"Salvar uma exclusão para {count} entidades selecionadas? Os filtros de entidades dos painéis permanecerão inalterados.\",\"bulkExcludeReferenced\":\"O dashboard salvo faz referência a {count} delas.\",\"bulkSaved\":\"{changed} de {requested} escolhas manuais foram alteradas e salvas em uma única edição. Os filtros de entidades dos painéis permanecem inalterados.\",\"bulkSavedSkippedOne\":\"{changed} de {requested} escolhas manuais foram alteradas e salvas em uma única edição. Uma linha ficou como estava porque o Home Assistant não tem uma entidade com esse nome. Os filtros de entidades dos painéis permanecem inalterados.\",\"bulkSavedSkippedOther\":\"{changed} de {requested} escolhas manuais foram alteradas e salvas em uma única edição. {skipped} linhas ficaram como estavam porque o Home Assistant não tem entidades com esses nomes. Os filtros de entidades dos painéis permanecem inalterados.\",\"selectedNone\":\"Nenhuma selecionada\",\"selectedOne\":\"{count} selecionada\",\"selectedOther\":\"{count} selecionadas\",\"selectPage\":\"Selecionar todas as entidades exibidas\",\"selectEntity\":\"Selecionar {entity}\",\"columnEntity\":\"Entidade\",\"columnChanges\":\"Alterações\",\"columnBytes\":\"Dados\",\"columnPeriod\":\"última hora / último dia\",\"columnReason\":\"Motivo da exibição\",\"columnLastRead\":\"Última leitura\",\"columnMode\":\"Modo\",\"notRecorded\":\"Sem registro\",\"volumeNote\":\"Os valores em Alterações e Dados vêm do gravador do Home Assistant. São as mudanças de estado registradas para a entidade na última hora e no último dia e o tamanho do estado e dos atributos associados a essas mudanças. Esses valores estimam o que um painel inscrito na entidade recebe. Verde, âmbar e vermelho indicam, respectivamente, o terço inferior, o intermediário e o superior das entidades deste dashboard. Recarregue para obter números mais recentes. O Home Assistant calcula esses valores no máximo uma vez a cada cinco minutos.\",\"volumeUnavailable\":\"Os valores em Alterações e Dados não são exibidos porque o gravador do Home Assistant não está em execução.\",\"lastReadReportDay\":\"Última leitura: {day}\"}"),
		profiles: /* @__PURE__ */ JSON.parse("{\"title\":\"Perfis de hardware\",\"note\":\"Os perfis compartilhados atualizam automaticamente os painéis atribuídos ao serem salvos. Painéis offline são atualizados quando se reconectam. Os perfis fornecidos permanecem intactos; edite uma cópia para personalizá-los. Para recuperar um painel, use a seção “Migração e recuperação” abaixo.\",\"about\":\"Sobre os perfis de hardware\",\"library\":\"Perfis e histórico de revisões\",\"librarySize\":\"YAML armazenado: {size}\",\"delete\":\"Excluir revisão\",\"deleteConfirm\":\"Excluir permanentemente esta revisão de “{profile}” da biblioteca do Home Assistant? As cópias nos painéis são mantidas. Um painel ainda pode precisar da cópia da biblioteca para recuperação.\",\"deleted\":\"Revisão excluída da biblioteca.\",\"new\":\"Novo perfil\",\"fork\":\"Editar uma cópia\",\"discard\":\"Descartar alterações\",\"yaml\":\"YAML do perfil (cole YAML para importar)\",\"save\":\"Salvar perfil\",\"target\":\"Painel de destino\",\"inspect\":\"Atualizar status do painel\",\"preview\":\"Validar para o painel\",\"deliver\":\"Enviar ao painel\",\"panelProfiles\":\"Perfis neste painel\",\"capture\":\"Copiar versão do painel para a biblioteca\",\"activate\":\"Ativar versão da biblioteca (reiniciar aplicativo)\",\"chooseProfile\":\"Escolha um perfil ou revisão\",\"choosePanel\":\"Escolha um painel\",\"stock\":\"Fornecido\",\"custom\":\"Personalizado\",\"offline\":\"offline\",\"stockHelp\":\"As versões fornecidas permanecem inalteradas. A edição salva uma versão personalizada.\",\"customHelp\":\"Editar a revisão mais recente atualiza todos os painéis que a seguem. Ao salvar, são mantidas as revisões anteriores de que um painel possa precisar.\",\"unsaved\":\"Alterações não salvas. Use “Verificar” para testá-las sem salvar. Salvar um perfil compartilhado atualiza os painéis que o seguem.\",\"keepDraft\":\"Salve ou descarte as alterações antes de escolher outro perfil.\",\"forkHelp\":\"Edite e salve um perfil personalizado independente. Os painéis que seguem o original mantêm o perfil atual.\",\"failed\":\"A operação falhou. Atualize e tente novamente.\",\"working\":\"Processando…\",\"saved\":\"Perfil salvo na biblioteca.\",\"refreshed\":\"Status do painel atualizado.\",\"validated\":\"O resultado da validação chegou. Revise os detalhes antes de enviar.\",\"delivered\":\"Versão enviada. O perfil atual do painel foi mantido.\",\"activationRequested\":\"Ativação solicitada. Atualize o status após a reinicialização do aplicativo para verificar a revisão ativa.\",\"refused\":\"O painel não concluiu esta operação. Revise os detalhes.\",\"activationState\":\"Estado da ativação\",\"active\":\"Perfil ativo\",\"reportedProfile\":\"Perfil informado\",\"reload\":\"Recarregar biblioteca e atribuições\",\"profileType\":\"Tipo de painel fornecido\",\"chooseType\":\"Escolha um tipo de painel\",\"assignType\":\"Usar perfil como padrão compartilhado do tipo\",\"clearType\":\"Limpar padrão compartilhado do tipo\",\"assignPanel\":\"Usar perfil neste painel\",\"clearPanel\":\"Limpar exceção do painel\",\"storedAssignments\":\"Atribuições salvas (a exceção do painel tem prioridade)\",\"desired\":\"Perfil desejado\",\"assignmentSaved\":\"Atribuição salva. Os painéis atribuídos serão atualizados automaticamente.\",\"offlineDesired\":\"Painel offline. A atribuição salva é mantida e aplicada quando ele se reconecta. O perfil em execução ainda não foi confirmado.\",\"reconcile\":\"Transferir revisão atribuída para este painel\",\"reconcileResult\":\"Resultados da entrega recebidos. Os painéis atribuídos também são atualizados automaticamente; verifique abaixo o estado de execução confirmado.\",\"migrate\":\"Copiar inventário do painel para a biblioteca\",\"migration\":\"Atualizar comprovante de cópia\",\"migrationComplete\":\"Cópia completa do inventário exportado.\",\"migrationIncomplete\":\"Cópia incompleta. As revisões locais mantidas e as referências de recuperação estão listadas abaixo.\",\"migrationBound\":\"A captura preserva as revisões originais e as referências de recuperação. Configurações efetivas idênticas podem compartilhar um perfil gerenciado. Este comprovante não é um backup completo nem permite remover os originais do painel.\",\"noMigration\":\"Nenhum comprovante de cópia de inventário para este painel.\",\"recovery\":\"Bytes de recuperação mantidos\",\"chooseRecovery\":\"Escolha uma versão\",\"recoveryHelp\":\"Os bytes de recuperação são mantidos separadamente dos perfis utilizáveis da biblioteca. A exportação preserva exatamente o YAML mantido; ela não o valida, atribui nem ativa.\",\"export\":\"Exportar YAML de recuperação exato\",\"exported\":\"YAML de recuperação exato exportado.\",\"storageLoading\":\"Carregando armazenamento de perfis…\",\"storageReady\":\"O armazenamento de perfis permite gravação.\",\"storageReadOnly\":\"O armazenamento de perfis é somente leitura. Você ainda pode visualizar e verificar perfis. Não é possível salvar nem fazer atribuições.\",\"storageUnreadable\":\"Não foi possível ler o armazenamento de perfis. As alterações centrais estão desativadas. Os perfis fornecidos exibidos não representam uma biblioteca vazia e íntegra. Recarregue após restaurar o armazenamento.\",\"conflict\":\"A biblioteca mudou. Seu rascunho foi mantido e as atribuições foram atualizadas. Confira o estado atual e depois repita explicitamente a ação desejada.\",\"selection\":\"Seleção do painel\",\"stateAssigned\":\"Revisão atribuída\",\"stateUnassigned\":\"Sem atribuição\",\"stateAmbiguous\":\"Atribuição ambígua: vários tipos de painel ou perfis padrão correspondem. Revise esses tipos e os padrões compartilhados. Se preciso, defina uma exceção explícita para o painel.\",\"statePending\":\"Aguardando atualização automática do perfil\",\"stateDelivered\":\"Revisão transferida; ativação inalterada\",\"stateRefused\":\"Transferência recusada\",\"assignmentChanged\":\"As atribuições mudaram durante a transferência. As transferências concluídas são mantidas abaixo. As atribuições atuais foram atualizadas; confira-as antes de tentar novamente de forma explícita.\",\"validate\":\"Validar\",\"validating\":\"Validando YAML…\",\"validationNeedsPanel\":\"Para verificar, é preciso ter um painel conectado. Escolha um em “Verificar em”.\",\"valid\":\"Perfil válido.\",\"incompatible\":\"O perfil não é compatível; corrija os problemas informados.\",\"invalidProfile\":\"Perfil inválido\",\"noIssues\":\"Nenhum problema de validação.\",\"notValidated\":\"Ainda não verificado. Use “Verificar” para testar este YAML no painel sem salvá-lo.\",\"yamlChanged\":\"O YAML foi alterado. Verifique-o antes de salvar.\",\"yamlChangedIssue\":\"O YAML foi alterado. Verifique-o para atualizar a lista de problemas.\",\"lineColumn\":\"linha {line}:{column}\",\"deliverSection\":\"Ferramentas do painel\",\"assignSection\":\"Padrão compartilhado do tipo\",\"assignHelp\":\"Use um perfil compartilhado para painéis que correspondam ao mesmo tipo fornecido. Salvar alterações atualiza automaticamente todos os painéis que seguem esse perfil.\",\"panelOverrideSection\":\"Usar um perfil diferente para um painel\",\"panelOverrideHelp\":\"Qualquer painel pode usar outro perfil completo. Escolha o destino em Ferramentas do painel e defina a exceção. Removê-la restaura o padrão compartilhado do tipo.\",\"effectiveTypeDefault\":\"Origem efetiva: padrão compartilhado do tipo\",\"effectivePanelOverride\":\"Origem efetiva: exceção do painel\",\"effectiveUnassigned\":\"Origem efetiva: nenhuma atribuição\",\"effectiveAmbiguous\":\"Origem efetiva: tipos correspondentes não resolvidos\",\"effectiveUnavailable\":\"Origem efetiva: não determinada novamente\",\"selectAuto\":\"Usar seleção automática\",\"rollback\":\"Reverter perfil\",\"selectAutoConfirm\":\"Usar a seleção automática de perfil em {panel}? O aplicativo do painel pode reiniciar.\",\"rollbackConfirm\":\"Restaurar o último perfil funcional de {panel}? O aplicativo do painel pode reiniciar.\",\"automaticRecoveryUncertain\":\"Este painel não informa qual perfil será usado pela seleção automática. O perfil padrão do Panel Assistant pode substituir o perfil escolhido pelo painel.\",\"centralRecoveryManaged\":\"Uma atribuição central ou a política do perfil padrão pode prevalecer sobre esta ação de recuperação.\",\"recoverySection\":\"Migração e recuperação\",\"validationTitle\":\"Validação\",\"comparedActive\":\"Comparação com o perfil ativo\",\"comparePending\":\"Verifique o YAML atual para compará-lo com o perfil em uso.\",\"compareNoChanges\":\"Nenhuma alteração semântica em relação ao perfil ativo.\",\"compareUnset\":\"(não definido)\",\"saveFollowers\":\"Salvar atualiza automaticamente {count} painéis que seguem este perfil. Painéis offline são atualizados quando se reconectam.\",\"saveProfile\":\"Salvar cria a próxima revisão deste perfil compartilhado. Os painéis que o usam são atualizados automaticamente.\",\"copyHelp\":\"Esta é uma cópia independente. Os painéis que seguem o original mantêm o perfil atual.\",\"openProfileFirst\":\"O perfil não está aberto no editor. Selecione-o novamente para enviá-lo.\",\"saveNew\":\"Ao salvar, um novo perfil personalizado será adicionado.\",\"sharedReplaced\":\"Outra pessoa alterou ou excluiu este perfil desde que você o abriu. Use “Editar uma cópia” para guardar suas alterações em um novo perfil ou “Descartar alterações” para carregar a versão atual.\",\"copyNeedsChange\":\"Este YAML já existe como perfil personalizado. Altere a cópia antes de salvar; os perfis existentes e os painéis que os seguem permanecem inalterados.\",\"revisionHistory\":\"Revisão anterior (somente leitura); edite uma cópia para usá-la separadamente.\",\"followingSection\":\"Atualizações automáticas de perfis\",\"followingHelp\":\"Os perfis fornecidos seguem automaticamente as atualizações da distribuição. Os perfis compartilhados seguem as edições salvas. Aqui são listados apenas os painéis aguardando ou que precisam de atenção.\",\"desiredRevision\":\"Revisão desejada\",\"appliedRevision\":\"Revisão em execução confirmada\",\"stateOffline\":\"Aguardando o painel se reconectar\",\"stateApplying\":\"Aplicando perfil\",\"stateApplied\":\"Aplicado\",\"stateRejected\":\"Perfil rejeitado; último perfil funcional mantido\",\"stateRolledBack\":\"Perfil revertido; último perfil funcional mantido\",\"stateUnsupported\":\"Os perfis automáticos exigem atualização do app do painel\",\"stateError\":\"Falha na atualização do perfil\",\"stateUnknown\":\"Não confirmado\",\"noFollowers\":\"Não há painéis disponíveis.\",\"discoveryActive\":\"As regras de descoberta dos perfis estão ativas.\",\"discoveryPending\":\"As regras de descoberta dos perfis aguardam inicialização.\",\"discoveryFailed\":\"Não foi possível iniciar algumas regras de descoberta dos perfis.\",\"discoverySection\":\"Descoberta\",\"migrationGroups\":\"Configurações efetivas idênticas compartilham um perfil. As revisões e os nomes originais permanecem no comprovante.\",\"sourceRevisions\":\"Revisões originais\",\"savedFollowing\":\"Perfil salvo. Os painéis que o seguem são atualizados automaticamente.\",\"historical\":\"Revisão anterior\",\"editingShared\":\"Editando perfil compartilhado\",\"fleetHelp\":\"Comece pelos perfis informados pelos seus painéis e suas atribuições salvas. Desative o interruptor para explorar o restante da biblioteca.\",\"fleetReading\":\"Lendo perfis dos seus painéis…\",\"fleetUnknown\":\"Não foi possível ler alguns painéis. O uso atual de perfis nesses painéis é desconhecido.\",\"fleetEmpty\":\"Nenhum perfil correspondente da biblioteca foi informado ou atribuído. Desative o interruptor para explorar todos os perfis ou copie uma revisão do painel para a biblioteca usando as ferramentas do painel.\",\"fleetOnlyOnPanel\":\"Esta revisão exata está apenas no painel. Use as ferramentas do painel para copiá-la para a biblioteca.\",\"fleetCount\":\"Painéis que informam este perfil: {count}\",\"usageSection\":\"Onde este perfil é usado\",\"usageHelp\":\"Os perfis informados pelos painéis e as atribuições salvas são exibidos separadamente. Apenas a correspondência do hardware não significa que um perfil esteja em uso.\",\"usageNone\":\"Nenhum painel informou este perfil.\",\"usageFollowing\":\"Seguindo este perfil\",\"usageLastObserved\":\"Último perfil observado; uso atual não confirmado\",\"updatesSummary\":\"Painéis inscritos: {enrolled} de {total} · atualizados: {current} · aguardando: {waiting} · precisam de atenção: {attention}\",\"updateSource\":\"Origem da atualização\",\"sourceSupplied\":\"Perfil fornecido automaticamente\",\"sourceType\":\"Padrão compartilhado por tipo\",\"sourcePanel\":\"Exceção por painel\",\"sourceAssigned\":\"Atribuição salva\",\"sourceNotEnrolled\":\"Não inscrito\",\"stateCurrent\":\"Atualizado\",\"runningUnknown\":\"Perfil em execução não confirmado\",\"updateTarget\":\"Destino da atualização\",\"stateNotEnrolled\":\"Não inscrito\",\"effectiveSupplied\":\"Origem efetiva: padrão automático fornecido\",\"viewFleetOnly\":\"Somente perfis usados pelos seus painéis\",\"panelsSection\":\"Seus painéis\",\"panelsHelp\":\"Cada painel usa automaticamente o perfil correspondente ao seu hardware, a menos que você escolha outro aqui.\",\"panelsCount\":\"Painéis: {count}\",\"panelsAttention\":\"Precisam de atenção: {count}\",\"panelsOffline\":\"{count} offline\",\"columnPanel\":\"Painel\",\"columnProfile\":\"Perfil\",\"columnState\":\"Estado\",\"profileFor\":\"Perfil de {panel}\",\"automatic\":\"Automático\",\"automaticNamed\":\"Automático · {profile}\",\"everyType\":\"{profile} · todos do tipo {type}\",\"stateUpToDate\":\"Atualizado\",\"stateRunning\":\"Em uso\",\"offlineShort\":\"Offline\",\"updatesOnReconnect\":\"Será atualizado quando o painel se reconectar\",\"keptLastWorking\":\"Manteve o último perfil funcional\",\"sendAgain\":\"Enviar novamente\",\"editSection\":\"Editar um perfil\",\"profileMenu\":\"Perfil\",\"groupUsed\":\"Em uso nos seus painéis\",\"groupEarlier\":\"Versões anteriores de {profile}\",\"groupCustom\":\"Outros perfis personalizados\",\"groupSupplied\":\"Outros perfis fornecidos\",\"readOnlyVersion\":\"Versão {label} (somente leitura)\",\"usedBy\":\"Em uso em {panels}.\",\"yamlLines\":\"YAML do perfil · linhas: {count}\",\"openFull\":\"Abrir em janela inteira\",\"closeFull\":\"Fechar janela inteira\",\"grip\":\"Arraste para mostrar mais linhas\",\"deleteVersion\":\"Excluir esta versão…\",\"checkSection\":\"Verificar em um painel\",\"checkOn\":\"Verificar em\",\"check\":\"Verificar\",\"checkHelp\":\"O painel testa o perfil sem salvá-lo nem colocá-lo em uso.\",\"sendSection\":\"Enviar\",\"saveNothing\":\"Ainda não há nada para salvar.\",\"tryOn\":\"Experimentar em {panel}\",\"tryOnHelp\":\"Troca o perfil de {panel} por este. Os demais painéis mantêm seus perfis. Para voltar ao perfil anterior, use “Seus painéis”.\",\"tryNeedsSave\":\"Salve o perfil primeiro.\",\"useForType\":\"Usar em todos os painéis do tipo {type}\",\"useForTypeHelp\":\"Os painéis com este hardware que usam o perfil automático passarão a usar este perfil. Os painéis para os quais você escolheu um perfil mantêm o perfil atual.\",\"stopForType\":\"Deixar de usar nos painéis do tipo {type}\",\"stopForTypeHelp\":\"Esses painéis voltam a usar o perfil automático.\",\"noType\":\"Abra um perfil para usá-lo em todos os painéis com o hardware correspondente.\",\"toolsSub\":\"· o que está instalado em um painel\",\"toolsPanel\":\"Painel\",\"refresh\":\"Atualizar\",\"installedNone\":\"Nenhum perfil neste painel está em uso ou corresponde ao hardware do painel.\",\"installedOffline\":\"{panel} está offline.\",\"installedReading\":\"Consultando {panel}…\",\"chipRunning\":\"Em uso\",\"chipSwitching\":\"Trocando de perfil\",\"chipLastRunning\":\"Último registro: em uso\",\"chipLastSwitching\":\"Último registro: trocando de perfil\",\"rowAuto\":\"selecionado automaticamente para este hardware\",\"rowPinned\":\"selecionado para este painel\",\"rowMatches\":\"corresponde a este hardware\",\"copyToLibrary\":\"Copiar para a biblioteca\",\"useThis\":\"Usar este perfil\",\"matchedOn\":\"Critérios atendidos: {predicates}\",\"matchPredicate\":\"{field}: {actual} (regra: {operator} “{value}”)\",\"matchProductName\":\"nome do produto\",\"matchModel\":\"modelo\",\"matchDevice\":\"dispositivo\",\"matchEquals\":\"é igual a\",\"matchStartsWith\":\"começa com\",\"matchContains\":\"contém\",\"panelFacts\":\"Este painel informa o nome de produto {product}, o modelo {model} e o dispositivo {device}. Esses dados são usados para identificar os perfis fornecidos correspondentes.\",\"lastReply\":\"Última resposta do painel\",\"recoveryTitle\":\"Recuperação\",\"recoverySub\":\"· quando há um problema com o perfil de um painel\",\"recoveryFor\":\"Para {panel}, selecionado em “Verificar em” e “Ferramentas do painel”. Cada ação pode reiniciar o aplicativo do painel.\",\"goAutomatic\":\"Voltar à seleção automática\",\"rollBackLast\":\"Restaurar o último perfil funcional\",\"previousVersions\":\"Versões anteriores\",\"openInEditor\":\"Abrir no editor\",\"previousHelp\":\"Abre a versão em “Editar um perfil” como um novo perfil ainda não salvo. Nada muda até você salvá-lo.\",\"openedCopy\":\"Aberto como um novo perfil ainda não salvo. Nada muda até você salvá-lo.\",\"runsProfile\":\"Em uso no painel: {profile}\",\"lastRanProfile\":\"Em uso na última consulta: {profile}\",\"rowSelected\":\"selecionado para este painel, ainda não está em uso\",\"chooseTypeHelp\":\"Escolha o hardware ao qual este perfil personalizado se destina.\"}"),
		backups: {
			reclaimPending: "A limpeza de backups do painel está pendente.",
			reclaimCompleted: "A limpeza de backups do painel foi concluída.",
			reclaimRetained: "Os arquivos de backup locais foram mantidos no painel.",
			reclaimFailed: "Não foi possível concluir a limpeza de backups do painel.",
			reclaimBytes: "Foram liberados {size} no painel.",
			reclaimBusy: "O painel está ocupado.",
			reclaimOffline: "O painel está offline.",
			reclaimUnsupported: "Esta versão do aplicativo do painel não oferece suporte à limpeza.",
			reclaimChanged: "O backup local mudou antes da limpeza.",
			reclaimLocalRecovery: "O painel ainda precisa de uma cópia de recuperação local.",
			reclaimAmbiguous: "Não foi possível verificar o backup local.",
			reclaimDeleteFailed: "O painel não conseguiu remover o backup local.",
			reclaimCentralUnavailable: "Não foi possível verificar a cópia de recuperação no Home Assistant.",
			reclaimExpired: "A solicitação de limpeza expirou.",
			reclaimReadOnly: "O armazenamento do painel está em modo somente leitura.",
			reclaimTransferFailed: "Não foi possível copiar o backup local para o Home Assistant.",
			recoveryFiles: "Arquivos de recuperação manual",
			recoveryFilesHelp: "Baixe um arquivo SQLite para recuperação manual.",
			backupPinned: "Este backup ainda é necessário para a limpeza de backups do painel.",
			intro: "O Panel Assistant guarda uma cópia das configurações de cada painel todos os dias, sempre que elas mudam e antes de cada atualização do aplicativo. A restauração devolve o painel a um estado anterior. Um painel novo pode ser configurado a partir do backup de um painel antigo.",
			loading: "Carregando backups…",
			loadFailed: "Não foi possível carregar os backups.",
			noPanels: "Nenhum painel foi adicionado ainda.",
			removed: "Removido",
			removedPanelName: "{panel} (removido)",
			lastBackup: "Último backup {time} · {reason}",
			noBackups: "Ainda não há backups",
			automaticBackupsUnavailable: "Os backups automáticos precisam de um aplicativo de painel conectado que possa fazer backups sem aprovação. A opção “Fazer backup agora” pode pedir aprovação no painel.",
			whenBackedUp: "O primeiro backup será feito na próxima verificação diária. Para fazê-lo agora, selecione “Fazer backup agora”.",
			checkStored: "Última verificação {time}: as configurações mudaram e um backup foi salvo",
			checkUnchanged: "Última verificação {time}: nada mudou",
			checkFailed: "Última verificação {time}: não foi possível fazer o backup do painel",
			notChecked: "Ainda não verificado",
			spaceUsed: "Os backups deste painel ocupam {size}",
			removedNote: "O painel foi removido do Home Assistant em {removed}. Os backups dele serão excluídos em {due}. Até lá, é possível restaurar um painel novo a partir de um desses backups.",
			triggerScheduled: "Backup diário",
			triggerChange: "Alteração nas configurações",
			triggerBeforeUpdate: "Antes de uma atualização do aplicativo",
			triggerBeforeRestore: "Antes de uma restauração",
			triggerManual: "Backup sob demanda",
			backupsOne: "1 backup salvo",
			backupsMany: "{count} backups salvos",
			appBuild: "compilação {build} do aplicativo",
			backUpNow: "Fazer backup agora",
			backingUp: "Fazendo backup…",
			backedUp: "Backup concluído.",
			backUpFailed: "Não foi possível fazer o backup do painel. Ele precisa estar conectado ao Home Assistant.",
			download: "Baixar",
			downloadFailed: "Não foi possível baixar o backup.",
			restore: "Restaurar…",
			delete: "Excluir",
			deleteConfirm: "Excluir o backup de {time}? Esta ação não pode ser desfeita.",
			deleted: "Backup excluído.",
			deleteFailed: "Não foi possível excluir o backup.",
			notKept: "Esse backup não está mais disponível.",
			fromAnother: "Restaurar a partir do backup de outro painel",
			fromAnotherHelp: "Se este painel substitui outro, use um backup do painel antigo como ponto de partida.",
			chooseBackup: "Escolha um backup",
			restoreTitle: "Restaurar {panel} usando o próprio backup, feito em {time}?",
			restoreTitleOther: "Restaurar {panel} a partir do backup de {source} feito em {time}?",
			previewing: "Consultando {panel} para saber o que mudaria com este backup…",
			previewNoSummary: "O painel não informou o que mudaria com a restauração.",
			previewSettings: "Configurações a restaurar: {count}",
			previewProfiles: "Perfis do painel a restaurar: {count}",
			previewWakeWords: "Palavras de ativação a restaurar: {count}",
			previewCompanion: "A sessão de login no aplicativo Home Assistant Companion seria restaurada.",
			previewSkipped: "Itens ignorados por não se aplicarem a este painel: {items}",
			previewRestart: "O painel será reiniciado para concluir a restauração.",
			previewStateUnavailable: "Não foi possível ler parte do estado salvo neste backup. Os dados correspondentes no painel ficarão como estão.",
			restoreSafety: "Antes de restaurar, o Panel Assistant salva um backup do estado atual de {panel}, para que a restauração possa ser desfeita.",
			restoreNow: "Restaurar agora",
			cancel: "Cancelar",
			close: "Fechar",
			restoring: "Fazendo backup de {panel} antes de restaurar…",
			restoreStarted: "{panel} está restaurando o backup.",
			restoreNotBackedUp: "Não foi possível fazer o backup do painel antes da restauração, por isso nada foi restaurado.",
			restoreRefused: "O painel não restaurou o backup: {reason}",
			restoreFailed: "Não foi possível iniciar a restauração. Nada foi alterado.",
			notConnected: "Para restaurar, o painel precisa estar conectado ao Panel Assistant. Nada foi alterado.",
			panelBusy: "O painel está ocupado com outra operação, como uma atualização. Nada foi alterado. Tente novamente quando a operação terminar.",
			previewFailed: "O painel não pôde gerar a prévia da restauração deste backup, por isso nada foi alterado. Ele precisa estar conectado ao Home Assistant."
		},
		overview: {
			empty: "Ainda não há painéis vinculados ao Home Assistant.",
			summaryPanels: "{count} painéis",
			summaryPanelsOne: "{count} painel",
			summaryOnline: "{count} on-line",
			summaryAttention: "{count} precisam de atenção",
			summaryAttentionOne: "{count} precisa de atenção",
			summaryRestarting: "{count} reiniciando",
			summaryOffline: "{count} off-line",
			statusOnline: "On-line",
			statusConnected: "Conectado",
			statusAttention: "Atenção",
			statusOffline: "Off-line",
			statusNotLoaded: "Não carregado",
			statusRestarting: "Reiniciando",
			status_another_home_assistant: "Com sessão iniciada em outra instância do Home Assistant",
			status_cannot_reach_home_assistant: "Não consegue acessar o Home Assistant",
			status_certificate_untrusted: "Não confia no certificado do Home Assistant",
			status_not_signed_in: "Sem sessão iniciada no Home Assistant",
			restart_update: "Atualizando · volta em cerca de um minuto",
			restart_settings: "Aplicando configurações · volta em instantes",
			restart_recovery: "Em recuperação · volta em instantes",
			restart_reboot: "Reiniciando · volta em cerca de um minuto",
			repairOpen: "Há um item em aberto na seção Reparos para este painel",
			moreRepairs: "{text} (+{count})",
			fix: "Corrigir",
			app: "App",
			update: "atualização {version}",
			updateOpen: "Abrir esta atualização para instalá-la",
			address: "Endereço",
			up: "Tempo de atividade",
			lastSeen: "Último contato",
			ago: "há {time}",
			cpu: "CPU",
			memory: "Memória",
			soc: "SoC",
			wifi: "Wi-Fi",
			screen: "Tela",
			brightness: "Brilho",
			off: "desligada",
			dashboard: "Dashboard",
			dashboardTitle: "Exibe o dashboard ou o recarrega se já estiver aberto",
			identify: "Identificar",
			identifying: "Identificando…",
			view: "Ver e controlar",
			viewOnly: "Ver",
			reboot: "Reiniciar",
			rebootNow: "Reiniciar agora",
			cancel: "Cancelar",
			failed: "Não foi possível acessar {panel}. Nada foi alterado.",
			whyOffline: "Os controles voltam quando o painel se reconectar.",
			whyRestarting: "Os controles voltam quando o painel estiver disponível novamente.",
			whyNoSession: "Os controles voltam quando o painel se conectar ao Panel Assistant.",
			refresh: "↻ Atualizar",
			close: "Fechar",
			back: "← Voltar",
			launcher: "Tela inicial",
			androidSettings: "Configurações do Android",
			capturing: "Capturando a tela…",
			tapHint: "Clique na imagem para tocar no mesmo ponto no painel.",
			viewOnlyHint: "Este painel pode mostrar a tela, mas não aceita toques remotos.",
			shotFailed: "O painel não enviou uma captura de tela. Tente usar Atualizar.",
			sendingTap: "Enviando toque…",
			tapDone: "Toque enviado. Captura de tela atualizada.",
			tapUnknown: "O resultado do toque é desconhecido. Capturando a tela…",
			tapUnknownDone: "O resultado do toque é desconhecido. Esta é a tela atual do painel.",
			sending: "Enviando…",
			sentShort: "Enviado.",
			sent: "Enviado. Capturando a tela…",
			sentDone: "Enviado. Captura de tela atualizada.",
			commandFailed: "O painel não executou o comando. Nada foi alterado."
		}
	},
	uk: {
		sidebar: {
			reportOpen: "Надіслати розробнику",
			reportDisclosure: "Надсилаючи звіт, ви передаєте розробнику через приватну службу підтримки відомості про панель і всі доступні нещодавні попередження від неї.",
			reportPreview: "Попередній перегляд звіту",
			reportCopy: "Копіювати звіт",
			reportReference: "Номер звіту",
			reportCopyReference: "Копіювати номер звіту",
			reportClose: "Закрити",
			reportSend: "Надіслати",
			reportLoading: "Підготовка звіту…",
			reportSending: "Надсилання звіту…",
			reportSent: "Звіт надіслано.",
			reportRefresh: "Звіт більше недоступний. Закрийте й знову відкрийте це вікно, щоб оновити звіт.",
			reportLoadFailed: "Не вдалося підготувати звіт. Закрийте й знову відкрийте це вікно, щоб спробувати ще раз.",
			reportSendFailed: "Не вдалося надіслати звіт. Виберіть «Надіслати», щоб спробувати ще раз.",
			reportCopied: "Скопійовано до буфера обміну.",
			reportSelected: "Текст виділено. Скористайтеся командою копіювання на своєму пристрої.",
			title: "Panel Assistant",
			versionLabel: "{version}, збірка {build}",
			menu: "Відкрити навігацію",
			choosePanel: "Панель",
			more: "Інші параметри",
			addPanel: "Додати панель",
			integrationSettings: "Налаштування інтеграції",
			device: "Пристрій цієї панелі в Home Assistant",
			showDevice: "Показати пристрій",
			github: "GitHub",
			unreachable: "недоступна",
			connectionDetails: "Деталі з’єднання",
			connectionPoll: "Остання успішна перевірка стану: {time} ({age}).",
			connectionNoPoll: "Успішних перевірок стану не зафіксовано.",
			connectionSessionUp: "Панель має активний сеанс із Home Assistant.",
			connectionSessionDown: "Панель не має активного сеансу з Home Assistant.",
			connectionAttempt: "Home Assistant спробував під’єднатися за адресою {address}: {outcome}.",
			connectionNoAttempt: "Для поточної адреси не зафіксовано жодної прямої перевірки стану.",
			connectionSeconds: "{count} с тому",
			connectionMinutes: "{count} хв тому",
			connectionHours: "{count} год тому",
			connectionDays: "{count} дн. тому",
			connectionTimeout: "час очікування на результат перевірки стану вичерпано",
			connectionRefused: "у з’єднанні відмовлено",
			connectionTls: "не вдалося встановити захищене з’єднання",
			connectionDns: "не вдалося визначити адресу за іменем вузла",
			connectionInvalid: "під час перевірки стану отримано недійсну відповідь",
			connectionIdentity: "ідентифікатор пристрою, що відповів, не збігся з ідентифікатором цієї панелі",
			connectionFailed: "не вдалося перевірити стан",
			connectionAnswered: "панель відповіла на запит перевірки стану",
			restarting: "Перезапускається ({reason})",
			restartingNext: "Ця панель повернеться автоматично. Оновлювати сторінку не потрібно.",
			not_loaded: "не завантажено",
			opening: "Відкриття {panel}…",
			loadingHint: "Зачекайте мить",
			empty: "Панелей ще не приєднано.",
			failed: "Не вдалося відкрити панель. Незабаром спробу буде повторено.",
			admin: "Цю сторінку має відкрити адміністратор.",
			unreachableBody: "Home Assistant зараз не може зв’язатися з цією панеллю.",
			notLoadedBody: "Цю панель не завантажено в Home Assistant.",
			closed: "Цю панель було закрито.",
			frameTitle: "Інтерфейс панелі",
			picklesStory: "Панда Pickles утік і спричиняє безлад. Він повільний та впертий, тому його повернення може зайняти трохи часу.",
			unreachableNext: "Перевірте, чи панель увімкнена та під’єднана до вашої мережі.",
			notLoadedNext: "Відкрийте «Налаштування інтеграції», щоб перевірити з’єднання з цією панеллю.",
			failedNext: "Зачекайте трохи, поки ми повторимо спробу, або виберіть іншу панель.",
			closedNext: "Виберіть іншу панель або зачекайте, поки ця панель під’єднається знову.",
			pillOpening: "Відкриття",
			pillUnreachable: "Недоступна",
			pillNotLoaded: "Не завантажено",
			pillRetrying: "Повторна спроба",
			pillClosed: "Закрито"
		},
		updateIndicator: {
			updateStatus: "Оновлення Panel Assistant",
			updatePrereleaseOn: "Оновлення до передрелізних версій увімкнено.",
			updatePrereleaseOff: "Оновлення до передрелізних версій вимкнено.",
			updatePrereleaseDisabled: "На сторінці пристрою HACS у розділі Вимкнені сутності відкрийте Попередня версія. У налаштуваннях сутності ввімкніть опцію Увімкнено та виберіть Оновити. Коли з’явиться перемикач Попередня версія, увімкніть його.",
			updatePrereleaseUnknown: "Стан оновлень до передрелізних версій недоступний.",
			updateOpenStore: "Відкрити налаштування магазину",
			updateOpenHacsDevice: "Відкрити пристрій HACS",
			updateAvailable: "Доступна версія Panel Assistant {version}",
			updateInstalling: "Встановлюється Panel Assistant {version}…",
			updateCurrent: "У вас версія {version}.",
			updateNotes: "Примітки до випуску",
			updateInstall: "Встановити…",
			updateRestartTitle: "Перезапустіть Home Assistant, щоб завершити оновлення",
			updateRestartDetail: "Версію {installed} встановлено, але версія {loaded} працюватиме до перезапуску Home Assistant.",
			updateRestart: "Перезапустити…",
			updateRestartConfirm: "Перезапустити Home Assistant зараз? Під час перезапуску він буде недоступний.",
			updateRestartNow: "Перезапустити",
			updateCancel: "Скасувати",
			updateRestartFailed: "Не вдалося перезапустити Home Assistant: {error}"
		},
		haInstall: {
			title: "Встановити Panel Assistant на панель",
			introduction: "Під’єднайте панель до цього комп’ютера кабелем USB. Нове вікно знайде її та встановить програму.",
			release: "Версія",
			loading: "Завантаження версій…",
			catalogError: "Не вдалося завантажити список версій.",
			empty: "Поки що немає доступних версій. Спробуйте ще раз пізніше.",
			choose: "Рекомендована версія",
			otherVersions: "Обрати іншу версію",
			testing: "Тестова версія",
			devBuild: "розр.",
			retry: "Спробувати ще раз",
			start: "Продовжити",
			cancel: "Скасувати",
			ready: "",
			unavailable: "Засіб встановлення недоступний. Оновіть Panel Assistant і повторіть спробу.",
			admin: "Попросіть адміністратора Home Assistant встановити панелі.",
			waiting: "Продовжуйте в новому вікні.",
			preparing: "Підготовка програми…",
			downloading: "Підготовка програми…",
			verifying: "Підготовка програми…",
			verified: "Продовжуйте в новому вікні.",
			installed: "Panel Assistant встановлено. Завершіть налаштування панелі у вікні, яке ви відкрили для встановлення, а потім закрийте цю вкладку.",
			cancelled: "Скасовано.",
			popup_blocked: "Браузер заблокував нове вікно. Дозвольте спливні вікна для цієї сторінки та натисніть «Продовжити».",
			invalid_request: "Спочатку виберіть версію.",
			failed: "Не вдалося. Натисніть «Продовжити», щоб спробувати ще раз."
		},
		installer: {
			title: "Налаштуйте панель",
			preparing: "Підготовка програми…",
			preparingSlow: "Підготовка програми ще триває. Залиште вкладку Home Assistant відкритою.",
			connectHeading: "Під’єднайте панель",
			connectBody: "Під’єднайте панель до цього комп’ютера кабелем USB, а потім натисніть «Знайти мою панель».",
			usbDebugging: "Налагодження USB має бути ввімкнено в налаштуваннях розробника на панелі.",
			usbDebuggingHelp: "Як це ввімкнути",
			connect: "Знайти мою панель",
			allowHeading: "Дозволити цьому комп’ютеру",
			allowBody: "На панелі позначте «Завжди дозволяти з цього комп’ютера» й торкніться «Дозволити», щоб Panel Assistant міг пізніше оновлювати її без кабелю.",
			checkingPanel: "Перевірка панелі…",
			confirmHeading: "Готово до встановлення",
			confirmBody: "Це встановить програму й зробить її головним екраном панелі. Panel Assistant не видаляє і не вимикає інші ваші програми.",
			install: "Встановити",
			restartedDifferentVersion: "Попередня спроба встановлення використовувала іншу версію. Цю спробу відкладено вбік.",
			alreadyInstalledHeading: "Уже встановлено",
			alreadyInstalledBody: "Ця версія вже є на панелі. Продовжуйте, щоб завершити її налаштування; нічого не копіюється й не перевстановлюється.",
			continueSetup: "Продовжити",
			progressHeading: "Встановлення",
			stepCopying: "Копіювання програми на панель…",
			stepFinishingCopy: "Завершення копіювання…",
			stepInstalling: "Встановлення…",
			stepStarting: "Запуск програми…",
			stepPermissions: "Надання програмі всього необхідного для роботи…",
			stepOpening: "Відкриття налаштування панелі…",
			stepWebView: "Оновлення рушія браузера панелі…",
			stepWebViewUpdated: "Рушій браузера панелі актуальний.",
			stepWebViewKept: "Рушій браузера панелі залишено без змін.",
			keepConnected: "Залиште кабель під’єднаним до завершення.",
			doneHeading: "Встановлено",
			doneOpening: "Перехід до налаштування панелі…",
			doneManual: "Завершіть налаштування на екрані панелі.",
			openSetup: "Відкрити налаштування панелі",
			errorHeading: "Не вдалося",
			tryAgain: "Спробувати ще раз",
			backToHa: "Назад до Home Assistant",
			details: "Подробиці для служби підтримки",
			unsupported: "Цей браузер не може взаємодіяти з пристроями USB. Відкрийте цю сторінку в Chrome або Edge на комп’ютері.",
			handoffFailure: "Не вдалося отримати програму з Home Assistant. Поверніться до Home Assistant і почніть знову.",
			noSelection: "Панель не вибрано. Натисніть «Знайти мою панель» і виберіть її зі списку або спробуйте інший кабель: деякі кабелі живлять панель, але не передають даних.",
			connectionTimeout: "Панель не відповіла. Перевірте, чи кабель щільно під’єднано, або замініть його: кабель може живити панель, але не передавати даних.",
			disconnected: "Панель було від’єднано. Під’єднайте її знову, дочекайтеся запуску й натисніть «Спробувати ще раз».",
			cancelled: "Скасовано.",
			pageClosed: "Сторінку було закрито.",
			progress: "Перебіг",
			installProgress: "Перебіг встановлення",
			licenses: "Ліцензії сторонніх компонентів",
			doneAnotherHomeAssistant: "На цій панелі виконано вхід в інший екземпляр Home Assistant. Змініть на панелі екземпляр Home Assistant і увійдіть, щоб підключити її тут.",
			reconnectedHeading: "Panel Assistant знову має доступ до цієї панелі",
			reconnectedBody: "Застосунок уже є на цій панелі, тож нічого не встановлено. Тепер Home Assistant може оновлювати її через вашу мережу."
		},
		errors: {
			installErrorGeneric: "Щось пішло не так. Залиште панель під’єднаною та натисніть «Спробувати ще раз».",
			installErrorUsbBusy: "Інша програма використовує USB-з’єднання. Закрийте інші програми, які використовують USB-з’єднання панелі, а потім натисніть «Спробувати ще раз».",
			installErrorBusy: "На панелі вже триває інше встановлення. Зачекайте хвилину й повторіть спробу.",
			installErrorStorage: "Браузеру не вдалося зберегти перебіг роботи. Дозвольте цьому сайту зберігати дані й повторіть спробу.",
			installErrorTarget: "Було під’єднано іншу панель. Під’єднайте ту саму панель і повторіть спробу.",
			installErrorArtifact: "Не вдалося перевірити завантажену програму. Поверніться до Home Assistant і почніть знову.",
			installErrorNotClean: "На цій панелі вже є програма. Натомість оновіть її з Home Assistant.",
			installErrorIncompatible: "Ця панель не може запускати цю версію програми.",
			installErrorConnection: "З’єднання з панеллю перервалося. Залиште її під’єднаною та натисніть «Спробувати ще раз».",
			installErrorHealth: "Програму встановлено, але вона ще не запустилася. Зачекайте трохи й повторіть спробу.",
			installErrorPermissions: "Програму встановлено, але її дозволи не вдалося підтвердити. Повторна спроба безпечна: залиште панель під’єднаною та натисніть «Спробувати ще раз»."
		},
		journey: {
			version: "Версія",
			connect: "Під’єднатися",
			install: "Встановити",
			setup: "Налаштувати"
		},
		sidebarReason: {
			update: "оновлення",
			settings: "налаштування",
			recovery: "відновлення",
			reboot: "перезавантаження"
		},
		support: {
			stopped: "Зупинено",
			cause: "Причина",
			failedCheck: "Невдала перевірка",
			error: "Помилка",
			release: "Версія",
			panel: "Панель",
			copied: "Скопійовано",
			savedProgress: "Збережений прогрес",
			earlierCopy: "Попередня копія",
			stagedCopy: "Підготовлена копія",
			setAside: "Відкладено вбік",
			alreadyInstalled: "Уже встановлено",
			permissions: "Дозволи",
			setupAddress: "Адреса налаштування",
			setupHandover: "Передача до налаштування",
			displaySizing: "Розмір відображення й тексту",
			networkAdb: "ADB через мережу",
			copiedDetail: "Надіслано {bytes} байт; очікується підтвердження від панелі",
			none: "Немає",
			setupMissing: "Не знайдено; налаштування триває на панелі",
			webview: "WebView"
		},
		allPanels: /* @__PURE__ */ JSON.parse("{\"menu\":\"Меню\",\"allPanels\":\"Усі панелі\",\"panelsGroup\":\"Панелі\",\"tabOverview\":\"Огляд\",\"tabSettings\":\"Налаштування\",\"tabLogs\":\"Журнали\",\"logsCard\":\"Журнали панелей\",\"logsCardHelp\":\"Для всіх панелей, зокрема доданих пізніше, діють одне місце призначення й один рівень журналу. Якщо для місця призначення вибрано «Вимкнено», вкладка «Журнали» показує рядки в реальному часі лише доти, доки вона відкрита.\",\"logsHelp\":\"Про журнали панелей\",\"close\":\"Закрити\",\"descDestination\":\"Куди кожна панель надсилає свої журнали.\",\"descHost\":\"Ім’я або адреса сервера Syslog чи повна HTTP URL-адреса.\",\"descPort\":\"Порт Syslog на цьому сервері.\",\"descAlso\":\"Також зберігати копію в Home Assistant.\",\"descAppLevel\":\"Найнижчий рівень важливості повідомлень програми, які надсилаються.\",\"descSystemLevel\":\"Найнижчий рівень важливості повідомлень Android, які надсилаються.\",\"destination\":\"Місце призначення\",\"destinationOff\":\"Вимкнено\",\"destinationHomeAssistant\":\"Журнал Home Assistant\",\"destinationUdp\":\"Syslog (UDP)\",\"destinationTcp\":\"Syslog (TCP)\",\"destinationHttp\":\"HTTP\",\"destinationSaved\":\"{endpoint} ({protocol}), збережено на панелі «{panel}»\",\"host\":\"Хост або HTTP URL\",\"port\":\"Порт\",\"alsoHomeAssistant\":\"Також записувати в журнал Home Assistant\",\"appLevel\":\"Рівень журналу програми\",\"systemLevel\":\"Рівень журналу системи\",\"levelOff\":\"Вимкнено\",\"levelVerbose\":\"Докладний\",\"levelDebug\":\"Налагодження\",\"levelInfo\":\"Інформація\",\"levelWarning\":\"Попередження\",\"levelError\":\"Помилка\",\"levelFatal\":\"Критичний\",\"saving\":\"Збереження…\",\"saved\":\"Збережено. Панелі, що надсилають журнали, повторно підключаються, щоб застосувати нове налаштування.\",\"errorHost\":\"Введіть хост або HTTP URL.\",\"errorSaved\":\"Це збережене місце призначення більше недоступне. Виберіть інше.\",\"errorInvalid\":\"Перевірте хост, URL і порт.\",\"errorFailed\":\"Panel Assistant не зберіг налаштування. Спробуйте ще раз.\",\"filterPanel\":\"Панель\",\"filterSource\":\"Джерело\",\"filterPriority\":\"Мінімальний рівень\",\"sourceAll\":\"Усі джерела\",\"sourceApp\":\"Програма\",\"sourceSystem\":\"Система\",\"sourceConsole\":\"Консоль браузера\",\"logsOff\":\"Якщо для місця призначення журналів вибрано «Вимкнено», ця вкладка показує рядки в реальному часі лише доти, доки вона відкрита. Щоб зберігати ці рядки, виберіть місце призначення в розділі «Налаштування».\",\"logsNotConnected\":\"Панель «{panel}» не підключена й тому зараз не надсилає журнали.\",\"logsNotOffered\":\"На панелі «{panel}» працює програма, яка не надсилає свої журнали до Panel Assistant.\",\"openSettings\":\"Змінити в Налаштуваннях\",\"logsHint\":\"Рядки, які Panel Assistant отримав від кожної панелі з моменту запуску Home Assistant: спочатку найновіші, до 500 на панель. Вони не зберігаються.\",\"logsEmpty\":\"Рядків журналу ще немає. Нові рядки з’являтимуться тут, коли панелі їх надсилатимуть.\",\"tabEntities\":\"Фільтр сутностей\",\"tabProfiles\":\"Профілі\",\"tabBackups\":\"Резервні копії\",\"pause\":\"Призупинити\",\"resume\":\"Відновити\",\"clear\":\"Очистити\",\"follow\":\"Стежити за новими рядками\",\"filterText\":\"Фільтрувати рядки\",\"searchCard\":\"Панелі, відомі іншим програмам\",\"searchLabel\":\"Шукати їх після запуску Home Assistant\",\"descSearch\":\"Один раз, через 15 хвилин після запуску Home Assistant і лише за відсутності активних завдань, Panel Assistant перевіряє пристрої, відомі Fully Kiosk, Shelly, ESPHome та застосунку Home Assistant Companion, і пропонує знайдені серед них панелі в розділі «Виявлено». За вже доданими адресами запити не надсилаються. Відкриття пункту «Додати інтеграцію» завжди запускає цей пошук.\",\"searchSaved\":\"Збережено.\",\"descriptions\":\"Описи\",\"gesturesCard\":\"Жести\",\"gestureAbout\":\"Опис жесту «{gesture}»\",\"gestureNothing\":\"Без дії\",\"gestureAdd\":\"Додати жест\",\"gestureAddDesc\":\"Edges, two fingers, held corners and the wave. One-finger swipes and taps stay with the dashboard's cards. Fixed on every panel: bottom edge swipe up (navigation bar), seven taps top-left (unlock) and touch to wake.\",\"gestureChoose\":\"Вибрати…\",\"gestureRunsInHa\":\"Виконується в Home Assistant із назвою цієї панелі та її приміщенням.\",\"gestureHelpHa\":\"Скрипти, автоматизації, дії в приміщенні та подія жесту виконуються в Home Assistant із назвою панелі, її приміщенням і жестом. Тож один варіант працює в кожній кімнаті.\",\"gestureDiffers\":\"Відрізняється\",\"gestureDiffersLine\":\"{panel}: {action}.\",\"gestureReset\":\"Скинути\",\"gestureResetLabel\":\"Скинути жест «{gesture}» на панелі {panel} до значення в розділі «Усі панелі»\",\"gestureSaved\":\"Збережено. Підключені панелі застосують це налаштування одразу, решта — коли підключаться знову.\",\"gestureResetDone\":\"Скинуто. Ця панель знову використовує налаштування з розділу «Усі панелі».\",\"gestureErrorPanel\":\"Ця панель не підключена, тож зараз її власне налаштування скинути не можна.\",\"gestureErrorRefused\":\"Панель не скинула власне налаштування. Спробуйте ще раз.\",\"gestureTriggerEdgeTop\":\"Провести вниз від верхнього краю\",\"gestureDescEdgeTop\":\"Почніть на відстані не більше ніж 24 dp від верхнього краю й проведіть униз.\",\"gestureTriggerEdgeLeft\":\"Провести всередину від лівого краю\",\"gestureDescEdgeLeft\":\"Одним пальцем від лівого краю.\",\"gestureTriggerEdgeRight\":\"Провести всередину від правого краю\",\"gestureDescEdgeRight\":\"Одним пальцем від правого краю.\",\"gestureTriggerTwoLeft\":\"Провести двома пальцями ліворуч\",\"gestureDescTwoLeft\":\"У будь-якому місці інформаційної панелі.\",\"gestureTriggerTwoRight\":\"Провести двома пальцями праворуч\",\"gestureDescTwoRight\":\"У будь-якому місці інформаційної панелі.\",\"gestureTriggerTwoUp\":\"Провести двома пальцями вгору\",\"gestureDescTwoUp\":\"У будь-якому місці інформаційної панелі.\",\"gestureTriggerTwoDown\":\"Провести двома пальцями вниз\",\"gestureDescTwoDown\":\"У будь-якому місці інформаційної панелі.\",\"gestureTriggerTwoDoubleTap\":\"Двічі торкнутися двома пальцями\",\"gestureDescTwoDoubleTap\":\"У будь-якому місці інформаційної панелі.\",\"gestureTriggerHoldTopLeft\":\"Утримувати верхній лівий кут\",\"gestureDescHoldTopLeft\":\"Близько секунди. Сім швидких дотиків у цьому куті, як і раніше, розблоковують інформаційну панель.\",\"gestureTriggerHoldTopRight\":\"Утримувати верхній правий кут\",\"gestureDescHoldTopRight\":\"Близько секунди.\",\"gestureTriggerHoldBottomLeft\":\"Утримувати нижній лівий кут\",\"gestureDescHoldBottomLeft\":\"Близько секунди.\",\"gestureTriggerHoldBottomRight\":\"Утримувати нижній правий кут\",\"gestureDescHoldBottomRight\":\"Близько секунди.\",\"gestureTriggerWave\":\"Змах рукою, коли екран вимкнено\",\"gestureDescWave\":\"Проведіть рукою над панеллю, коли екран вимкнено. Лише для панелей із датчиком наближення.\",\"gestureGroupNavigation\":\"Навігація\",\"gestureGroupDashboards\":\"Інформаційні панелі\",\"gestureGroupScreen\":\"Екран\",\"gestureGroupPanel\":\"Панель\",\"gestureGroupCameras\":\"Камери\",\"gestureGroupAssist\":\"Assist\",\"gestureGroupScripts\":\"Скрипти\",\"gestureGroupAutomations\":\"Автоматизації\",\"gestureGroupArea\":\"Приміщення цієї панелі\",\"gestureGroupHomeAssistant\":\"Home Assistant\",\"gestureGroupMedia\":\"Медіа\",\"gestureTargetDashboards\":\"Відкрити {name}\",\"gestureTargetCameras\":\"Показати {name}\",\"gestureTargetScripts\":\"Запустити {name}\",\"gestureTargetAutomations\":\"Запустити {name}\",\"gestureActionBack\":\"Назад\",\"gestureActionNextView\":\"Наступне подання\",\"gestureActionPreviousView\":\"Попереднє подання\",\"gestureActionDefaultDashboard\":\"Типова інформаційна панель\",\"gestureActionReload\":\"Перезавантажити сторінку\",\"gestureActionSearch\":\"Швидкий пошук\",\"gestureActionWake\":\"Пробудити екран\",\"gestureActionScreenOff\":\"Вимкнути екран\",\"gestureActionScreensaver\":\"Запустити або зупинити заставку\",\"gestureActionBrightnessUp\":\"Збільшити яскравість\",\"gestureActionBrightnessDown\":\"Зменшити яскравість\",\"gestureActionNavbar\":\"Показати панель навігації\",\"gestureActionSettings\":\"Відкрити налаштування панелі\",\"gestureActionLauncher\":\"Панель запуску застосунків\",\"gestureActionLock\":\"Заблокувати або розблокувати інформаційну панель\",\"gestureActionGuide\":\"Показати довідник жестів\",\"gestureActionAssist\":\"Запустити Assist\",\"gestureActionAssistStop\":\"Зупинити Assist\",\"gestureActionAreaLightsOff\":\"Вимкнути світло в цьому приміщенні\",\"gestureActionAreaLightsOn\":\"Увімкнути світло в цьому приміщенні\",\"gestureActionEvent\":\"Надіслати подію жесту\",\"gestureActionPlayPause\":\"Відтворити або призупинити медіа на цій панелі\"}"),
		entityFilter: /* @__PURE__ */ JSON.parse("{\"liveUnavailable\":\"Оновлення в реальному часі недоступні. Показані дані можуть бути застарілими. Перезавантажте, щоб відновити з’єднання.\",\"prototype\":\"Development\",\"notice\":\"v1.1 development. Each manual choice is stored in the authoritative dashboard document immediately. Stored choices do not change panel entity filters. Earlier preview choices are not imported.\",\"about\":\"Про збережені рішення\",\"details\":\"Відомості про інформаційну панель\",\"title\":\"Серверний фільтр сутностей\",\"dashboard\":\"Інформаційна панель\",\"findings\":\"Результати аналізу\",\"findingsHelp\":\"«Позначити як розглянутий» фіксує факт розгляду результату цього типу в цьому поданні. «Схвалити» зберігає в даних інформаційної панелі скінченний список сутностей, визначених селектором. «Відновити» прибирає позначку про розгляд і скасовує схвалення цього селектора. Фільтри сутностей на панелях залишаться без змін.\",\"noFindings\":\"Під час цього аналізу нічого не виявлено. Це не доводить, що враховано всі сутності, які може зчитувати інформаційна панель.\",\"entities\":\"Сутності\",\"search\":\"Пошук на цій сторінці\",\"entityId\":\"Ідентифікатор сутності\",\"addPin\":\"Закріпити сутність\",\"entitiesHelp\":\"Кожна зміна режиму зберігається одразу. «Автоматично» скасовує закріплення або виключення. «Закріплено» зберігає рішення включити сутність, а «Виключено» — рішення виключити її. Позначте сутності, щоб змінити їх однією правкою. Позначки зберігаються під час переходу між сторінками. Можна закріпити ідентифікатор відомої Home Assistant сутності, навіть якщо вона не має поточного стану. Пошук фільтрує лише цю сторінку.\",\"noEntities\":\"Немає відповідних сутностей.\",\"previous\":\"Попередня\",\"next\":\"Наступна\",\"automatic\":\"Автоматично\",\"pinned\":\"Закріплено\",\"excluded\":\"Виключено\",\"invalidEntity\":\"Введіть ідентифікатор сутності малими літерами, наприклад light.kitchen, довжиною до 255 символів.\",\"conflict\":\"Збережені рішення змінено в іншому місці. Перезавантажте інформаційну панель, перш ніж знову вибрати дію.\",\"unknownDashboard\":\"Ця інформаційна панель більше недоступна. Перезавантажте список інформаційних панелей.\",\"confirmationRequired\":\"Для виключення потрібен актуальний аналіз інформаційної панелі. Якщо вона посилається на сутність, потрібне також актуальне підтвердження виключення. Перезавантажте дані перед повторною спробою.\",\"unavailable\":\"Актуальний аналіз інформаційної панелі недоступний. Зберегти виключення та схвалення селекторів неможливо. Перезавантажте дані, щоб оновити доступні відомості.\",\"invalidEdit\":\"Panel Assistant відхилив спробу зберегти це рішення. Перевірте його й спробуйте ще раз.\",\"failed\":\"Panel Assistant не вдалося виконати цей запит. Перезавантажте дані перед повторною спробою.\",\"excludeConfirm\":\"Збережена інформаційна панель посилається на {entity}. Зберегти виключення для цієї сутності? Фільтри сутностей на панелях залишаться без змін.\",\"loading\":\"Завантаження збережених даних інформаційної панелі…\",\"noDashboards\":\"Немає доступних інформаційних панелей.\",\"saving\":\"Збереження рішення…\",\"saved\":\"Рішення, прийняте вручну, збережено. Фільтри сутностей на панелях залишилися без змін.\",\"configReference\":\"Посилання з інформаційної панелі\",\"candidate\":\"Кандидат\",\"manual\":\"Збережене рішення, прийняте вручну\",\"modeFor\":\"Режим для {entity}\",\"page\":\"{first}–{last} з {total}\",\"summary\":\"Посилання з інформаційної панелі: {static} · Кандидати: {candidates} · Збережені закріплення: {pins} · Збережені виключення: {exclusions}\",\"analyzedAt\":\"Проаналізовано {time} · ревізія {revision}\",\"notAnalyzed\":\"Цю інформаційну панель ще не проаналізовано.\",\"findingSource\":\"Подання: {view} · {source}\",\"findingSize\":\"Кількість: {size}\",\"findingLimit\":\"Кількість: {size} · межа: {limit}\",\"reload\":\"Перезавантажити\",\"snapshotChanged\":\"Дані інформаційної панелі змінилися під час переходу між сторінками. Перезавантажте дані перед тим, як продовжити.\",\"staleIncarnation\":\"Цю інформаційну панель замінили. Перезавантажте дані, перш ніж знову вибрати дію.\",\"unknownEntity\":\"Home Assistant не знає цього ідентифікатора сутності. Для режимів «Закріплено» й «Виключено» потрібен поточний стан сутності або запис у реєстрі сутностей.\",\"storageError\":\"Panel Assistant не вдалося підтвердити збереження. Перезавантажте дані, щоб перевірити збережені рішення.\",\"unauthorized\":\"Потрібен доступ адміністратора. Перезавантажте дані після відновлення доступу.\",\"observed\":\"Спостережено\",\"refreshed\":\"Збережені дані інформаційної панелі перезавантажено. Фільтри сутностей на панелях залишилися без змін.\",\"findingAcknowledge\":\"Позначити як розглянутий\",\"findingAccept\":\"Схвалити\",\"findingRestore\":\"Відновити\",\"findingAcknowledged\":\"Розглянуто\",\"findingAccepted\":\"Схвалено\",\"findingStale\":\"Схвалення застаріло\",\"findingAbsent\":\"Більше немає\",\"findingPending\":\"Немає збереженого рішення\",\"findingAcceptConfirm\":\"Зберегти схвалення сутностей цього селектора ({size}, {source})? Збережені дані інформаційної панелі зміняться. Фільтри сутностей на панелях залишаться без змін.\",\"findingSaved\":\"Рішення щодо результату аналізу збережено. Фільтри сутностей на панелях залишилися без змін.\",\"findingChanged\":\"Цей результат аналізу змінився або більше недоступний. Перезавантажте дані, перш ніж знову вибрати дію.\",\"findingNotAcceptable\":\"Цей результат аналізу неможливо схвалити. Перезавантажте дані, щоб переглянути актуальний аналіз.\",\"findingConfirmationRequired\":\"Для схвалення потрібні актуальний аналіз інформаційної панелі та відповідне актуальне підтвердження. Перезавантажте дані перед повторною спробою.\",\"retiredTitle\":\"Архівні інформаційні панелі\",\"retiredLoad\":\"Завантажити каталог архівних документів\",\"retiredHelp\":\"Перегляньте попередні закріплення. Архівні закріплення можна скопіювати до поточного документа тієї самої інформаційної панелі. Поточні виключення матимуть пріоритет. Архівні виключення й рішення щодо результатів аналізу не копіюються. Фільтри сутностей на панелях залишаться без змін.\",\"retiredEmpty\":\"Немає архівних документів.\",\"retiredInspect\":\"Переглянути закріплення\",\"retiredAt\":\"Архівовано {time} · екземпляр {incarnation}\",\"retiredCounts\":\"Архівні закріплення: {pins} · Архівні виключення: {exclusions}\",\"retiredNoPins\":\"Цей архівний документ не містить закріплень.\",\"retiredAdopt\":\"Скопіювати архівні закріплення\",\"retiredTargetRequired\":\"Виберіть поточний документ цієї інформаційної панелі, щоб скопіювати до нього її архівні закріплення.\",\"retiredConfirm\":\"Скопіювати всі архівні закріплення ({pins}) з інформаційної панелі {dashboard} ({incarnation}) до її поточного документа? Поточні виключення матимуть пріоритет. Архівні виключення й рішення щодо результатів аналізу не копіюються. Фільтри сутностей на панелях залишаться без змін.\",\"retiredSaved\":\"Збережені закріплення: {added}. Уже закріплено: {already}. Пропущено через поточні виключення: {skipped}. Фільтри сутностей на панелях залишилися без змін.\",\"retiredNotFound\":\"Цей архівний документ більше недоступний. Завантажте каталог архівних документів знову.\",\"retirementPending\":\"Архівування не завершено. Закріплення поки не можна скопіювати. Перезавантажте дані після завершення архівування.\",\"retiredInvalid\":\"Не вдалося перевірити цей архівний документ. Скопіювати його закріплення неможливо.\",\"retiredAttribution\":\"Попередній вибір: {mode} · {actor} · {time}\",\"activateExclusion\":\"Активувати виключення\",\"inactiveLabel\":\"Неактивне виключення · {reason} · {time}\",\"inactiveUnknown\":\"Неактивне виключення · відомості недоступні\",\"inactivePanelConflict\":\"Конфлікт із панеллю\",\"inactivePreviouslyServed\":\"Панель раніше обслуговував сервер\",\"inactiveUnverifiedImport\":\"Імпортоване виключення потребує перевірки\",\"inactiveConfirm\":\"Активувати неактивне виключення для {entity} на інформаційній панелі {dashboard}? Попередня причина: {reason} · {time}. {impact} Активація прибере наявне закріплення цієї сутності, якщо воно є. Виключення буде збережено як активне. Фільтри сутностей на панелях залишаться без змін.\",\"inactiveStaticImpact\":\"Поточна конфігурація інформаційної панелі посилається на цю сутність. Активація виключає це посилання зі збережених даних інформаційної панелі.\",\"inactiveSaved\":\"Виключення активовано й збережено. Фільтри сутностей на панелях залишилися без змін.\",\"inactiveChanged\":\"Це неактивне виключення змінилося або більше недоступне. Перезавантажте дані, перш ніж активувати його.\",\"inactiveConfirmationRequired\":\"Для активації потрібні поточне рішення про неактивне виключення та підтвердження для інформаційної панелі. Перезавантажте дані перед повторною спробою.\",\"inactiveCount\":\"Неактивні виключення: {count}\",\"retiredRemove\":\"Видалити архівний запис\",\"retiredRemoveHelp\":\"Видаліть цей архівний запис назавжди. Поточна інформаційна панель і фільтри сутностей на панелях залишаться без змін.\",\"retiredRemoveConfirm\":\"Назавжди видалити архівний запис інформаційної панелі {dashboard} (екземпляр {incarnation})? Збережені в ньому закріплення, виключення й рішення щодо результатів аналізу буде видалено. Цю дію неможливо скасувати. Поточна інформаційна панель і фільтри сутностей на панелях залишаться без змін.\",\"retiredRemoved\":\"Архівний запис видалено.\",\"retiredRemovalMarker\":\"Видалення не завершено · {actor} · {time}\",\"retiredRemoveRetry\":\"Повторити видалення\",\"retiredRemovalPending\":\"Видалення цього архівного запису не завершено. Перезавантажте дані, завантажте каталог і виберіть «Повторити видалення». Перегляд і перенесення закріплень недоступні.\",\"statusUnavailable\":\"Недоступно\",\"documentTitle\":\"Назва інформаційної панелі: {title}\",\"documentKey\":\"Ключ інформаційної панелі: {key}\",\"registrationStatus\":\"Реєстрація: {status}\",\"registrationRegistered\":\"Зареєстровано\",\"registrationMissing\":\"Відсутня\",\"registrationReplaced\":\"Замінено\",\"observedCount\":\"Збережені спостереження: {count}\",\"clearObserved\":\"Очистити спостереження, отримані під час навчання\",\"clearObservedConfirm\":\"Очистити всі спостереження, отримані під час навчання для інформаційної панелі {dashboard} ({count})? Необроблені діагностичні дані та рішення, прийняті вручну, буде збережено. Цю дію неможливо скасувати. Фільтри сутностей на панелях залишаться без змін.\",\"observedCleared\":\"Спостереження, отримані під час навчання, очищено. Необроблені діагностичні дані та рішення, прийняті вручну, збережено. Фільтри сутностей на панелях залишилися без змін.\",\"reportDay\":\"Звітний день {day}\",\"lastChange\":\"Остання зміна набору сутностей у документі: {time} · додано: {added} · вилучено: {removed} · {reasons}\",\"discoveryTitle\":\"Як виявляють сутності\",\"discoveryHelp\":\"Panel Assistant виявляє сутності, які використовує ця інформаційна панель, за даними з трьох джерел. У кожному рядку вказано, коли востаннє виявлено сутності з відповідного джерела.\",\"discoveryServer\":\"Останнє зчитування конфігурації інформаційної панелі: {time}. Кількість знайдених сутностей: {count}. Конфігурацію зчитують під час збереження інформаційної панелі та щонайменше раз на годину.\",\"discoveryServerNever\":\"Конфігурацію інформаційної панелі ще не зчитано.\",\"discoveryPanel\":\"Звіти від панелей: кількість сутностей у звітах — {count}, час останнього звіту — {time}. Автоматично додано до фільтра, бо ці сутності були потрібні одній із панелей: {added}. Поза фільтром: {outside}.\",\"discoveryPanelNone\":\"Звіти від панелей: за останні 30 днів жодна панель не надіслала звіту щодо цієї інформаційної панелі.\",\"discoveryBrowser\":\"Редактор інформаційної панелі та браузери: кількість зафіксованих сутностей — {count}, час останнього спостереження — {time}. Із них поза фільтром: {outside}.\",\"discoveryBrowserNone\":\"Редактор інформаційної панелі та браузери: відстеження не ведеться. Panel Assistant не додає скрипт на сторінки Home Assistant, тому під час редагування інформаційної панелі сутності не фіксуються. Збереження інформаційної панелі запускає описане вище зчитування конфігурації.\",\"lastChangeUnavailable\":\"Остання зміна набору сутностей у документі: {status}\",\"coverageStatus\":\"Охоплення: {status}\",\"coverageUnqualified\":\"Не підтверджено\",\"panelConvergence\":\"Узгодженість стану панелей: {status}\",\"bulkPin\":\"Закріпити вибрані\",\"bulkAutomatic\":\"Автоматичний режим для вибраних\",\"bulkExclude\":\"Виключити вибрані\",\"bulkSelectFirst\":\"Спочатку виберіть хоча б одну сутність.\",\"bulkInactive\":\"У {count} із вибраних сутностей виключення очікує на активацію. Активуйте кожне виключення у відповідному рядку або зніміть позначку з цієї сутності.\",\"bulkExcludeConfirmOne\":\"Зберегти виключення для {count} вибраної сутності? Фільтри сутностей на панелях залишаться без змін.\",\"bulkExcludeConfirmOther\":\"Зберегти виключення для вибраних сутностей ({count})? Фільтри сутностей на панелях залишаться без змін.\",\"bulkExcludeReferenced\":\"Збережена інформаційна панель посилається на {count} із них.\",\"bulkSaved\":\"За одну правку змінено й збережено {changed} із {requested} режимів, вибраних вручну. Фільтри сутностей на панелях залишилися без змін.\",\"bulkSavedSkippedOne\":\"За одну правку змінено й збережено {changed} із {requested} режимів, вибраних вручну. Один рядок залишено без змін, бо в Home Assistant немає сутності з такою назвою. Фільтри сутностей на панелях залишилися без змін.\",\"bulkSavedSkippedOther\":\"За одну правку змінено й збережено {changed} із {requested} режимів, вибраних вручну. Без змін залишено {skipped} із цих рядків, бо в Home Assistant немає сутностей із такими назвами. Фільтри сутностей на панелях залишилися без змін.\",\"selectedNone\":\"Нічого не вибрано\",\"selectedOne\":\"Вибрано: {count}\",\"selectedOther\":\"Вибрано: {count}\",\"selectPage\":\"Вибрати всі відображені сутності\",\"selectEntity\":\"Вибрати {entity}\",\"columnEntity\":\"Сутність\",\"columnChanges\":\"Зміни\",\"columnBytes\":\"Дані\",\"columnPeriod\":\"остання година / остання доба\",\"columnReason\":\"Причина появи в списку\",\"columnLastRead\":\"Останнє зчитування\",\"columnMode\":\"Режим\",\"notRecorded\":\"Без запису\",\"volumeNote\":\"Значення у стовпцях «Зміни» й «Дані» надходять із реєстратора Home Assistant. Вони відображають зміни стану сутності, записані за останню годину та за останню добу, і розмір даних про стан та атрибути, пов’язаних із цими змінами. За цими значеннями можна приблизно оцінити, що отримує панель, підписана на сутність. Зелений, бурштиновий і червоний кольори позначають нижню, середню й верхню третини сутностей цієї інформаційної панелі. Повторне завантаження показує новіші значення. Home Assistant обчислює їх не частіше ніж раз на п’ять хвилин.\",\"volumeUnavailable\":\"Значення у стовпцях «Зміни» й «Дані» не відображаються, оскільки реєстратор Home Assistant не працює.\",\"lastReadReportDay\":\"Останнє зчитування: {day}\"}"),
		profiles: /* @__PURE__ */ JSON.parse("{\"title\":\"Апаратні профілі\",\"note\":\"Спільні профілі після збереження автоматично оновлюють призначені панелі. Панелі поза мережею оновлюються після повторного підключення. Надані профілі залишаються незмінними; для налаштування редагуйте копію. Щоб відновити панель, скористайтеся розділом «Міграція та відновлення» нижче.\",\"about\":\"Про апаратні профілі\",\"library\":\"Профілі та історія редакцій\",\"librarySize\":\"Збережені дані YAML: {size}\",\"delete\":\"Видалити редакцію\",\"deleteConfirm\":\"Назавжди видалити цю редакцію профілю «{profile}» з бібліотеки Home Assistant? Копії на панелях залишаться. Панелі все ще може знадобитися копія з бібліотеки для відновлення.\",\"deleted\":\"Редакцію видалено з бібліотеки.\",\"new\":\"Новий профіль\",\"fork\":\"Редагувати копію\",\"discard\":\"Відкинути зміни\",\"yaml\":\"YAML профілю (вставте YAML для імпорту)\",\"save\":\"Зберегти профіль\",\"target\":\"Цільова панель\",\"inspect\":\"Оновити стан панелі\",\"preview\":\"Перевірити для панелі\",\"deliver\":\"Передати на панель\",\"panelProfiles\":\"Профілі на цій панелі\",\"capture\":\"Скопіювати версію з панелі до бібліотеки\",\"activate\":\"Активувати версію з бібліотеки (перезапуск програми)\",\"chooseProfile\":\"Виберіть профіль або редакцію\",\"choosePanel\":\"Виберіть панель\",\"stock\":\"Вбудовані\",\"custom\":\"Власні\",\"offline\":\"офлайн\",\"stockHelp\":\"Вбудовані версії залишаються незмінними. Редагування зберігає власну версію.\",\"customHelp\":\"Редагування найновішої редакції оновлює всі панелі, які її використовують. Під час збереження залишаються попередні редакції, які можуть знадобитися панелі.\",\"unsaved\":\"Є незбережені зміни. Натисніть «Перевірити», щоб протестувати їх без збереження. Збереження спільного профілю оновлює панелі, які його використовують.\",\"keepDraft\":\"Збережіть або відкиньте зміни, перш ніж вибрати інший профіль.\",\"forkHelp\":\"Відредагуйте й збережіть незалежний власний профіль. Панелі, що використовують оригінал, збережуть поточний профіль.\",\"failed\":\"Не вдалося виконати операцію. Оновіть і спробуйте знову.\",\"working\":\"Виконується…\",\"saved\":\"Профіль збережено в бібліотеці.\",\"refreshed\":\"Стан панелі оновлено.\",\"validated\":\"Отримано результати перевірки. Перегляньте подробиці перед передаванням.\",\"delivered\":\"Версію передано. Поточний профіль панелі збережено без змін.\",\"activationRequested\":\"Запит на активацію надіслано. Оновіть стан після перезапуску програми, щоб перевірити активну версію.\",\"refused\":\"Панель не завершила цю операцію. Перегляньте подробиці.\",\"activationState\":\"Стан активації\",\"active\":\"Активний профіль\",\"reportedProfile\":\"Профіль, про який повідомила панель\",\"reload\":\"Перезавантажити бібліотеку та призначення\",\"profileType\":\"Наданий тип панелі\",\"chooseType\":\"Виберіть тип панелі\",\"assignType\":\"Використати профіль як спільний типовий для типу\",\"clearType\":\"Очистити спільну типову редакцію для типу\",\"assignPanel\":\"Використати профіль для цієї панелі\",\"clearPanel\":\"Очистити виняток панелі\",\"storedAssignments\":\"Збережені призначення (виняток панелі має пріоритет)\",\"desired\":\"Бажаний профіль\",\"assignmentSaved\":\"Призначення збережено. Призначені панелі оновляться автоматично.\",\"offlineDesired\":\"Панель поза мережею. Збережене призначення залишається й буде застосоване після повторного підключення. Профіль у роботі ще не підтверджено.\",\"reconcile\":\"Передати призначену редакцію на цю панель\",\"reconcileResult\":\"Отримано результати передавання. Призначені панелі також оновлюються автоматично; перевірте підтверджений стан роботи нижче.\",\"migrate\":\"Скопіювати інвентар панелі до бібліотеки\",\"migration\":\"Оновити підтвердження копіювання\",\"migrationComplete\":\"Копіювання експортованого інвентарю завершено.\",\"migrationIncomplete\":\"Копіювання неповне. Збережені локальні редакції та посилання для відновлення наведені нижче.\",\"migrationBound\":\"Копіювання зберігає оригінальні редакції та посилання для відновлення. Однакові чинні налаштування можуть використовувати спільний керований профіль. Це підтвердження не є повною резервною копією й не дозволяє видаляти оригінали з панелі.\",\"noMigration\":\"Для цієї панелі немає підтвердження копіювання інвентарю.\",\"recovery\":\"Збережені байти для відновлення\",\"chooseRecovery\":\"Виберіть версію\",\"recoveryHelp\":\"Байти для відновлення зберігаються окремо від придатних до використання профілів бібліотеки. Експорт точно зберігає наявний YAML; він не перевіряє, не призначає й не активує його.\",\"export\":\"Експортувати точний YAML для відновлення\",\"exported\":\"Точний YAML для відновлення експортовано.\",\"storageLoading\":\"Завантаження сховища профілів…\",\"storageReady\":\"Сховище профілів доступне для запису.\",\"storageReadOnly\":\"Сховище профілів доступне лише для читання. Збереження та призначення вимкнено. Профілі все ще можна переглядати й перевіряти.\",\"storageUnreadable\":\"Не вдалося прочитати сховище профілів. Центральні зміни вимкнено. Показані надані профілі не означають, що бібліотека порожня та справна. Перезавантажте після відновлення сховища.\",\"conflict\":\"Бібліотека змінилася. Чернетку збережено, а призначення оновлено. Перевірте поточний стан, а потім явно повторіть бажану дію.\",\"selection\":\"Вибір профілю на панелі\",\"stateAssigned\":\"Редакцію призначено\",\"stateUnassigned\":\"Немає призначення\",\"stateAmbiguous\":\"Призначення неоднозначне: відповідають кілька типів панелі або типових редакцій. Перегляньте відповідні типи та спільні типові редакції; за потреби явно задайте виняток для панелі.\",\"statePending\":\"Очікування автоматичного оновлення профілю\",\"stateDelivered\":\"Редакцію передано; активація без змін\",\"stateRefused\":\"Передавання відхилено\",\"assignmentChanged\":\"Призначення змінилися під час передавання. Завершені передавання збережено нижче. Поточні призначення оновлено; перевірте їх перед явною повторною спробою.\",\"validate\":\"Перевірити\",\"validating\":\"Перевірка YAML…\",\"validationNeedsPanel\":\"Для перевірки потрібна підключена панель. Виберіть її в полі «Перевірити на».\",\"valid\":\"Коректний профіль.\",\"incompatible\":\"Профіль несумісний; виправте зазначені проблеми.\",\"invalidProfile\":\"Некоректний профіль\",\"noIssues\":\"Проблем під час перевірки не виявлено.\",\"notValidated\":\"Ще не перевірено. Натисніть «Перевірити», щоб протестувати цей YAML на панелі без збереження.\",\"yamlChanged\":\"YAML змінено. Перевірте його перед збереженням.\",\"yamlChangedIssue\":\"YAML змінено. Перевірте його, щоб оновити список проблем.\",\"lineColumn\":\"рядок {line}:{column}\",\"deliverSection\":\"Інструменти панелі\",\"assignSection\":\"Спільна типова редакція для типу\",\"assignHelp\":\"Використовуйте один спільний профіль для панелей, що відповідають тому самому наданому типу. Збереження змін автоматично оновлює всі панелі, які використовують цей профіль.\",\"panelOverrideSection\":\"Використати інший профіль для окремої панелі\",\"panelOverrideHelp\":\"Будь-яка панель може використовувати інший повний профіль. Виберіть ціль у розділі Інструменти панелі та задайте виняток. Його видалення повертає спільний типовий профіль для типу.\",\"effectiveTypeDefault\":\"Чинне джерело: спільна типова редакція для типу\",\"effectivePanelOverride\":\"Чинне джерело: виняток для панелі\",\"effectiveUnassigned\":\"Чинне джерело: немає призначення\",\"effectiveAmbiguous\":\"Чинне джерело: відповідні типи не визначено однозначно\",\"effectiveUnavailable\":\"Чинне джерело: не визначено заново\",\"selectAuto\":\"Вибирати автоматично\",\"rollback\":\"Відновити профіль\",\"selectAutoConfirm\":\"Вибирати профіль автоматично на панелі {panel}? Застосунок панелі може перезапуститися.\",\"rollbackConfirm\":\"Відновити останній робочий профіль панелі {panel}? Застосунок панелі може перезапуститися.\",\"automaticRecoveryUncertain\":\"Ця панель не повідомляє, який профіль буде вибрано автоматично. Стандартний профіль Panel Assistant може замінити профіль, вибраний панеллю.\",\"centralRecoveryManaged\":\"Централізоване призначення або політика застосування профілю за замовчуванням можуть мати пріоритет над цією дією відновлення.\",\"recoverySection\":\"Міграція та відновлення\",\"validationTitle\":\"Перевірка\",\"comparedActive\":\"Порівняння з активним профілем\",\"comparePending\":\"Перевірте поточний YAML, щоб порівняти його з активним профілем.\",\"compareNoChanges\":\"Семантичних змін порівняно з активним профілем немає.\",\"compareUnset\":\"(не задано)\",\"saveFollowers\":\"Збереження автоматично оновлює {count} панелей, які використовують цей профіль. Панелі поза мережею оновлюються після повторного підключення.\",\"saveProfile\":\"Збереження створює наступну редакцію цього спільного профілю. Панелі, які його використовують, оновлюються автоматично.\",\"copyHelp\":\"Це незалежна копія. Панелі, що використовують оригінал, збережуть поточний профіль.\",\"openProfileFirst\":\"Профіль не відкрито в редакторі. Виберіть його ще раз, щоб надіслати.\",\"saveNew\":\"Під час збереження буде додано новий власний профіль.\",\"sharedReplaced\":\"Хтось змінив або видалив цей профіль після того, як ви його відкрили. Виберіть «Редагувати копію», щоб зберегти свої зміни в новому профілі, або «Відкинути зміни», щоб завантажити поточну версію.\",\"copyNeedsChange\":\"Цей YAML уже існує як власний профіль. Змініть копію перед збереженням; наявні профілі та панелі, які їх використовують, залишаться без змін.\",\"revisionHistory\":\"Попередня редакція (лише читання); відредагуйте копію, щоб використовувати її окремо.\",\"followingSection\":\"Автоматичні оновлення профілів\",\"followingHelp\":\"Надані профілі автоматично отримують оновлення дистрибутива. Спільні профілі отримують збережені зміни. Тут наведено лише панелі, які очікують або потребують уваги.\",\"desiredRevision\":\"Бажана редакція\",\"appliedRevision\":\"Підтверджена редакція в роботі\",\"stateOffline\":\"Очікування повторного підключення панелі\",\"stateApplying\":\"Застосування профілю\",\"stateApplied\":\"Застосовано\",\"stateRejected\":\"Профіль відхилено; збережено останній справний профіль\",\"stateRolledBack\":\"Профіль відкочено; збережено останній справний профіль\",\"stateUnsupported\":\"Автоматичні профілі потребують оновлення застосунку панелі\",\"stateError\":\"Помилка оновлення профілю\",\"stateUnknown\":\"Не підтверджено\",\"noFollowers\":\"Немає доступних панелей.\",\"discoveryActive\":\"Правила виявлення з профілів активні.\",\"discoveryPending\":\"Правила виявлення з профілів очікують запуску.\",\"discoveryFailed\":\"Не вдалося запустити деякі правила виявлення з профілів.\",\"discoverySection\":\"Виявлення пристроїв\",\"migrationGroups\":\"Однакові чинні налаштування використовують спільний профіль. Оригінальні редакції та назви залишаються в підтвердженні.\",\"sourceRevisions\":\"Оригінальні редакції\",\"savedFollowing\":\"Профіль збережено. Панелі, які його використовують, оновлюються автоматично.\",\"historical\":\"Попередня редакція\",\"editingShared\":\"Редагування спільного профілю\",\"fleetHelp\":\"Почніть із профілів, про які повідомляють ваші панелі, та їхніх збережених призначень. Вимкніть перемикач, щоб переглянути решту бібліотеки.\",\"fleetReading\":\"Зчитування профілів із ваших панелей…\",\"fleetUnknown\":\"Не вдалося зчитати деякі панелі. Невідомо, які профілі вони зараз використовують.\",\"fleetEmpty\":\"Жодного відповідного профілю з бібліотеки не повідомлено й не призначено. Вимкніть перемикач, щоб переглянути всі профілі, або скопіюйте ревізію панелі до бібліотеки за допомогою інструментів панелі.\",\"fleetOnlyOnPanel\":\"Ця конкретна ревізія є лише на панелі. Скористайтеся інструментами панелі, щоб скопіювати її до бібліотеки.\",\"fleetCount\":\"Кількість панелей, що повідомляють про цей профіль: {count}\",\"usageSection\":\"Де використовується цей профіль\",\"usageHelp\":\"Профілі, про які повідомляють панелі, та збережені призначення відображаються окремо. Сам збіг обладнання не означає, що профіль використовується.\",\"usageNone\":\"Жодна панель не повідомила про цей профіль.\",\"usageFollowing\":\"Дотримуються цього профілю\",\"usageLastObserved\":\"Останній спостережений профіль; поточне використання не підтверджено\",\"updatesSummary\":\"Зареєстровані панелі: {enrolled} із {total} · актуальні: {current} · очікують: {waiting} · потребують уваги: {attention}\",\"updateSource\":\"Джерело оновлення\",\"sourceSupplied\":\"Наданий профіль автоматично\",\"sourceType\":\"Спільний профіль типу за замовчуванням\",\"sourcePanel\":\"Перевизначення для панелі\",\"sourceAssigned\":\"Збережене призначення\",\"sourceNotEnrolled\":\"Не підключено\",\"stateCurrent\":\"Актуальний\",\"runningUnknown\":\"Активний профіль не підтверджено\",\"updateTarget\":\"Ціль оновлення\",\"stateNotEnrolled\":\"Не підключено\",\"effectiveSupplied\":\"Фактичне джерело: наданий автоматичний профіль за замовчуванням\",\"viewFleetOnly\":\"Лише профілі, які використовують ваші панелі\",\"panelsSection\":\"Ваші панелі\",\"panelsHelp\":\"Панель автоматично використовує профіль для свого обладнання, якщо ви не вибрали тут інший профіль.\",\"panelsCount\":\"Панелей: {count}\",\"panelsAttention\":\"Потребують уваги: {count}\",\"panelsOffline\":\"Поза мережею: {count}\",\"columnPanel\":\"Панель\",\"columnProfile\":\"Профіль\",\"columnState\":\"Стан\",\"profileFor\":\"Профіль для панелі {panel}\",\"automatic\":\"Автоматично\",\"automaticNamed\":\"Автоматично · {profile}\",\"everyType\":\"{profile} · усі панелі типу {type}\",\"stateUpToDate\":\"Актуальний\",\"stateRunning\":\"Активний\",\"offlineShort\":\"Поза мережею\",\"updatesOnReconnect\":\"Профіль оновиться після повторного підключення панелі\",\"keptLastWorking\":\"Залишено останній робочий профіль\",\"sendAgain\":\"Надіслати повторно\",\"editSection\":\"Редагувати профіль\",\"profileMenu\":\"Профіль\",\"groupUsed\":\"На ваших панелях\",\"groupEarlier\":\"Попередні версії профілю {profile}\",\"groupCustom\":\"Інші власні профілі\",\"groupSupplied\":\"Інші вбудовані профілі\",\"readOnlyVersion\":\"Версія {label} (лише читання)\",\"usedBy\":\"Використовують панелі: {panels}.\",\"yamlLines\":\"YAML профілю · рядків: {count}\",\"openFull\":\"Відкрити на все вікно\",\"closeFull\":\"Закрити повнорозмірне вікно\",\"grip\":\"Перетягніть, щоб показати більше рядків\",\"deleteVersion\":\"Видалити цю версію…\",\"checkSection\":\"Перевірити на панелі\",\"checkOn\":\"Перевірити на\",\"check\":\"Перевірити\",\"checkHelp\":\"Панель протестує профіль без збереження чи застосування.\",\"sendSection\":\"Надіслати\",\"saveNothing\":\"Поки що нічого зберігати.\",\"tryOn\":\"Випробувати на панелі {panel}\",\"tryOnHelp\":\"Перемикає панель {panel} на цей профіль. Інші панелі збережуть свої профілі. Попередній профіль можна повернути в розділі «Ваші панелі».\",\"tryNeedsSave\":\"Спочатку збережіть профіль.\",\"useForType\":\"Використовувати на всіх панелях типу {type}\",\"useForTypeHelp\":\"Панелі з цим обладнанням, які використовують автоматично підібраний профіль, перейдуть на цей профіль. Панелі, для яких ви вибрали профіль, збережуть свій профіль.\",\"stopForType\":\"Припинити використання для типу {type}\",\"stopForTypeHelp\":\"Ці панелі повернуться до автоматично підібраного профілю.\",\"noType\":\"Відкрийте профіль, щоб використовувати його на всіх панелях із відповідним обладнанням.\",\"toolsSub\":\"· що встановлено на вибраній панелі\",\"toolsPanel\":\"Панель\",\"refresh\":\"Оновити\",\"installedNone\":\"На цій панелі немає активних профілів або профілів, що відповідають її обладнанню.\",\"installedOffline\":\"Панель {panel} поза мережею.\",\"installedReading\":\"Зчитування даних панелі {panel}…\",\"chipRunning\":\"Активний\",\"chipSwitching\":\"Триває перемикання\",\"chipLastRunning\":\"Активний за останніми даними\",\"chipLastSwitching\":\"Тривало перемикання за останніми даними\",\"rowAuto\":\"вибрано автоматично для цього обладнання\",\"rowPinned\":\"вибрано для цієї панелі\",\"rowMatches\":\"відповідає цьому обладнанню\",\"copyToLibrary\":\"Копіювати до бібліотеки\",\"useThis\":\"Використовувати цей профіль\",\"matchedOn\":\"Збіг за такими ознаками: {predicates}\",\"matchPredicate\":\"{field}: {actual} (правило: {operator} «{value}»)\",\"matchProductName\":\"назва продукту\",\"matchModel\":\"модель\",\"matchDevice\":\"пристрій\",\"matchEquals\":\"дорівнює\",\"matchStartsWith\":\"починається з\",\"matchContains\":\"містить\",\"panelFacts\":\"Панель повідомляє назву продукту {product}, модель {model} і пристрій {device}. За цими даними визначаються відповідні вбудовані профілі.\",\"lastReply\":\"Остання відповідь панелі\",\"recoveryTitle\":\"Відновлення\",\"recoverySub\":\"· якщо виникла проблема з профілем панелі\",\"recoveryFor\":\"Для панелі {panel}, вибраної в полі «Перевірити на» й у розділі «Інструменти панелі». Кожна дія може перезапустити застосунок панелі.\",\"goAutomatic\":\"Повернутися до автоматичного вибору\",\"rollBackLast\":\"Відновити останній робочий профіль\",\"previousVersions\":\"Попередні версії\",\"openInEditor\":\"Відкрити в редакторі\",\"previousHelp\":\"Відкриває версію в розділі «Редагувати профіль» як новий незбережений профіль. Поки ви його не збережете, нічого не зміниться.\",\"openedCopy\":\"Відкрито як новий незбережений профіль. Поки ви його не збережете, нічого не зміниться.\",\"runsProfile\":\"Активний профіль: {profile}\",\"lastRanProfile\":\"Активний за останніми даними: {profile}\",\"rowSelected\":\"вибрано для цієї панелі, ще не активний\",\"chooseTypeHelp\":\"Виберіть обладнання, для якого призначено цей власний профіль.\"}"),
		backups: {
			reclaimPending: "Очищення резервних копій на панелі ще очікує.",
			reclaimCompleted: "Очищення резервних копій на панелі завершено.",
			reclaimRetained: "Локальні файли резервних копій залишилися на панелі.",
			reclaimFailed: "Не вдалося завершити очищення резервних копій на панелі.",
			reclaimBytes: "На панелі звільнено {size}.",
			reclaimBusy: "Панель зайнята.",
			reclaimOffline: "Панель поза мережею.",
			reclaimUnsupported: "Ця версія застосунку панелі не підтримує очищення.",
			reclaimChanged: "Локальна резервна копія змінилася перед очищенням.",
			reclaimLocalRecovery: "Панелі ще потрібна локальна копія для відновлення.",
			reclaimAmbiguous: "Не вдалося перевірити локальну резервну копію.",
			reclaimDeleteFailed: "Панель не змогла видалити локальну резервну копію.",
			reclaimCentralUnavailable: "Не вдалося перевірити копію для відновлення в Home Assistant.",
			reclaimExpired: "Термін дії запиту на очищення минув.",
			reclaimReadOnly: "Пам’ять панелі доступна лише для читання.",
			reclaimTransferFailed: "Не вдалося скопіювати локальну резервну копію в Home Assistant.",
			recoveryFiles: "Файли для ручного відновлення",
			recoveryFilesHelp: "Завантажте файл SQLite для ручного відновлення.",
			backupPinned: "Ця резервна копія ще потрібна для очищення резервних копій на панелі.",
			intro: "Panel Assistant зберігає копію налаштувань кожної панелі щодня, після кожної зміни налаштувань і перед кожним оновленням застосунку. Відновлення повертає панель до попереднього стану. Нову панель можна налаштувати з резервної копії старої.",
			loading: "Завантаження резервних копій…",
			loadFailed: "Не вдалося прочитати резервні копії.",
			noPanels: "Ще не додано жодної панелі.",
			removed: "Видалено",
			removedPanelName: "{panel} (видалено)",
			lastBackup: "Остання резервна копія {time} · {reason}",
			noBackups: "Резервних копій ще немає",
			automaticBackupsUnavailable: "Для автоматичного резервного копіювання потрібен підключений застосунок панелі, який може створювати копії без підтвердження. Дія «Створити резервну копію зараз» може потребувати підтвердження на панелі.",
			whenBackedUp: "Першу резервну копію буде створено під час наступної щоденної перевірки. Щоб створити її одразу, виберіть «Створити резервну копію зараз».",
			checkStored: "Остання перевірка {time}: налаштування змінилися, тому збережено резервну копію",
			checkUnchanged: "Остання перевірка {time}: нічого не змінилося",
			checkFailed: "Остання перевірка {time}: не вдалося створити резервну копію панелі",
			notChecked: "Ще не перевірено",
			spaceUsed: "Резервні копії цієї панелі займають {size}",
			removedNote: "Панель видалено з Home Assistant {removed}. Її резервні копії буде видалено {due}. До того часу одну з них можна використати для відновлення налаштувань на новій панелі.",
			triggerScheduled: "Щоденна резервна копія",
			triggerChange: "Зміна налаштувань",
			triggerBeforeUpdate: "Перед оновленням застосунку",
			triggerBeforeRestore: "Перед відновленням",
			triggerManual: "Резервна копія за запитом",
			backupsOne: "Збережено 1 резервну копію",
			backupsMany: "Збережено резервних копій: {count}",
			appBuild: "збірка застосунку {build}",
			backUpNow: "Створити резервну копію зараз",
			backingUp: "Створення резервної копії…",
			backedUp: "Резервну копію створено.",
			backUpFailed: "Не вдалося створити резервну копію панелі. Панель має бути підключена до Home Assistant.",
			download: "Завантажити",
			downloadFailed: "Не вдалося завантажити резервну копію.",
			restore: "Відновити…",
			delete: "Видалити",
			deleteConfirm: "Видалити резервну копію від {time}? Цю дію неможливо скасувати.",
			deleted: "Резервну копію видалено.",
			deleteFailed: "Не вдалося видалити резервну копію.",
			notKept: "Ця резервна копія більше недоступна.",
			fromAnother: "Відновити з резервної копії іншої панелі",
			fromAnotherHelp: "Якщо ця панель замінює іншу, почніть із резервної копії старої панелі.",
			chooseBackup: "Виберіть резервну копію",
			restoreTitle: "Відновити панель {panel} з її резервної копії від {time}?",
			restoreTitleOther: "Відновити панель {panel} з резервної копії панелі {source} від {time}?",
			previewing: "Запит до панелі {panel} про те, що змінилося б після відновлення з цієї копії…",
			previewNoSummary: "Панель не надала переліку можливих змін.",
			previewSettings: "Кількість налаштувань до відновлення: {count}",
			previewProfiles: "Кількість профілів панелі до відновлення: {count}",
			previewWakeWords: "Кількість слів активації до відновлення: {count}",
			previewCompanion: "Відновлення також поверне сеанс входу в застосунок Home Assistant Companion.",
			previewSkipped: "Пропущено, оскільки ці елементи не стосуються цієї панелі: {items}",
			previewRestart: "Для завершення відновлення панель перезапуститься.",
			previewStateUnavailable: "Не вдалося прочитати частину збереженого стану з цієї резервної копії. Відповідні дані на панелі залишаться без змін.",
			restoreSafety: "Перед відновленням Panel Assistant збереже резервну копію поточного стану панелі {panel}, щоб після відновлення можна було повернутися до попереднього стану.",
			restoreNow: "Відновити зараз",
			cancel: "Скасувати",
			close: "Закрити",
			restoring: "Створення резервної копії панелі {panel} перед відновленням…",
			restoreStarted: "На панелі {panel} триває відновлення з резервної копії.",
			restoreNotBackedUp: "Не вдалося спочатку створити резервну копію панелі, тому нічого не відновлено.",
			restoreRefused: "Панель не відновила дані з резервної копії: {reason}",
			restoreFailed: "Не вдалося розпочати відновлення. Нічого не змінено.",
			notConnected: "Для відновлення панель має бути підключена до Panel Assistant. Нічого не змінено.",
			panelBusy: "На панелі виконується інша операція, наприклад оновлення. Нічого не змінено. Спробуйте ще раз після завершення цієї операції.",
			previewFailed: "Панель не змогла показати попередній перегляд відновлення з цієї резервної копії, тому нічого не змінено. Панель має бути підключена до Home Assistant."
		},
		overview: {
			empty: "До Home Assistant ще не підключено жодної панелі.",
			summaryPanels: "Панелі: {count}",
			summaryPanelsOne: "{count} панель",
			summaryOnline: "У мережі: {count}",
			summaryAttention: "Потребують уваги: {count}",
			summaryAttentionOne: "{count} потребує уваги",
			summaryRestarting: "Перезавантаження: {count}",
			summaryOffline: "Поза мережею: {count}",
			statusOnline: "У мережі",
			statusConnected: "Підключено",
			statusAttention: "Потребує уваги",
			statusOffline: "Поза мережею",
			statusNotLoaded: "Не завантажено",
			statusRestarting: "Перезавантаження",
			status_another_home_assistant: "Вхід виконано в інший екземпляр Home Assistant",
			status_cannot_reach_home_assistant: "Не вдається зв’язатися з Home Assistant",
			status_certificate_untrusted: "Немає довіри до сертифіката Home Assistant",
			status_not_signed_in: "Вхід у Home Assistant не виконано",
			restart_update: "Оновлення · панель буде доступна приблизно за хвилину",
			restart_settings: "Застосування налаштувань · панель незабаром буде доступна",
			restart_recovery: "Відновлення · панель незабаром буде доступна",
			restart_reboot: "Перезавантаження · панель буде доступна приблизно за хвилину",
			repairOpen: "Для цієї панелі є відкрита проблема в розділі «Виправлення проблем»",
			moreRepairs: "{text} (+{count})",
			fix: "Виправити",
			app: "Застосунок",
			update: "оновлення {version}",
			updateOpen: "Відкрийте це оновлення, щоб установити його.",
			address: "Адреса",
			up: "Час роботи",
			lastSeen: "Останній зв’язок",
			ago: "{time} тому",
			cpu: "CPU",
			memory: "Пам’ять",
			soc: "SoC",
			wifi: "Wi-Fi",
			screen: "Екран",
			brightness: "Яскравість",
			off: "вимкнено",
			dashboard: "Інформаційна панель",
			dashboardTitle: "Показує інформаційну панель або перезавантажує її, якщо її вже відкрито",
			identify: "Ідентифікувати",
			identifying: "Ідентифікація…",
			view: "Перегляд і керування",
			viewOnly: "Перегляд",
			reboot: "Перезавантажити",
			rebootNow: "Перезавантажити зараз",
			cancel: "Скасувати",
			failed: "Не вдалося зв’язатися з панеллю {panel}. Нічого не змінилося.",
			whyOffline: "Керування стане доступним, коли панель знову підключиться.",
			whyRestarting: "Керування стане доступним, коли панель знову запрацює.",
			whyNoSession: "Керування стане доступним, коли панель підключиться до Panel Assistant.",
			refresh: "↻ Оновити",
			close: "Закрити",
			back: "← Назад",
			launcher: "Головний екран",
			androidSettings: "Налаштування Android",
			capturing: "Створення знімка екрана…",
			tapHint: "Клацніть зображення, щоб торкнутися відповідного місця на панелі.",
			viewOnlyHint: "Ця панель може показувати свій екран, але не приймає віддалених дотиків.",
			shotFailed: "Панель не надіслала знімок екрана. Спробуйте натиснути «Оновити».",
			sendingTap: "Надсилання дотику…",
			tapDone: "Дотик надіслано. Знімок екрана оновлено.",
			tapUnknown: "Результат дотику невідомий. Створюється знімок екрана…",
			tapUnknownDone: "Результат дотику невідомий. Так зараз виглядає екран панелі.",
			sending: "Надсилання…",
			sentShort: "Надіслано.",
			sent: "Надіслано. Створюється знімок екрана…",
			sentDone: "Надіслано. Знімок екрана оновлено.",
			commandFailed: "Панель не виконала команду. Нічого не змінилося."
		}
	},
	"zh-Hans": {
		sidebar: {
			reportOpen: "发送给开发者",
			reportDisclosure: "发送后，面板详情以及可获取的近期面板警告将通过私有支持服务提供给开发者。",
			reportPreview: "报告预览",
			reportCopy: "复制报告",
			reportReference: "报告编号",
			reportCopyReference: "复制编号",
			reportClose: "关闭",
			reportSend: "发送",
			reportLoading: "正在准备报告…",
			reportSending: "正在发送报告…",
			reportSent: "报告已发送。",
			reportRefresh: "报告已不可用。请关闭并重新打开此对话框以刷新报告。",
			reportLoadFailed: "无法准备报告。请关闭并重新打开此对话框以重试。",
			reportSendFailed: "无法发送报告。请选择“发送”以重试。",
			reportCopied: "已复制到剪贴板。",
			reportSelected: "文本已选中。请使用设备的复制命令。",
			title: "Panel Assistant",
			versionLabel: "{version} 构建 {build}",
			menu: "打开导航",
			choosePanel: "面板",
			more: "更多选项",
			addPanel: "添加面板",
			integrationSettings: "集成设置",
			device: "此面板的 Home Assistant 设备",
			showDevice: "显示设备",
			github: "GitHub",
			unreachable: "无法连接",
			connectionDetails: "连接详情",
			connectionPoll: "上次成功的健康检查：{time}（{age}）。",
			connectionNoPoll: "尚无成功的健康检查记录。",
			connectionSessionUp: "面板与 Home Assistant 之间有活动会话。",
			connectionSessionDown: "面板与 Home Assistant 之间没有活动会话。",
			connectionAttempt: "Home Assistant 尝试连接 {address}：{outcome}。",
			connectionNoAttempt: "尚无针对当前地址的直接健康检查记录。",
			connectionSeconds: "{count} 秒前",
			connectionMinutes: "{count} 分钟前",
			connectionHours: "{count} 小时前",
			connectionDays: "{count} 天前",
			connectionTimeout: "健康检查超时",
			connectionRefused: "连接被拒绝",
			connectionTls: "安全连接失败",
			connectionDns: "无法解析地址",
			connectionInvalid: "健康检查收到无效响应",
			connectionIdentity: "响应的设备与此面板不匹配",
			connectionFailed: "健康检查失败",
			connectionAnswered: "面板已响应健康检查",
			restarting: "正在重启（{reason}）",
			restartingNext: "此面板会自动重新显示，无需刷新。",
			not_loaded: "未加载",
			opening: "正在打开 {panel}…",
			loadingHint: "请稍候",
			empty: "尚未接入任何面板。",
			failed: "无法打开面板。稍后会再次尝试。",
			admin: "此页面必须由管理员打开。",
			unreachableBody: "Home Assistant 目前无法连接到此面板。",
			notLoadedBody: "此面板尚未在 Home Assistant 中加载。",
			closed: "此面板已关闭。",
			frameTitle: "面板界面",
			picklesStory: "熊猫 Pickles 逃跑了，正在到处捣乱。他动作慢又固执，要把他带回来可能需要一点时间。",
			unreachableNext: "请检查面板是否已开机并连接到您的网络。",
			notLoadedNext: "打开集成设置，检查此面板的连接。",
			failedNext: "请稍候，我们正在重试；您也可以选择其他面板。",
			closedNext: "请选择其他面板，或等待此面板重新连接。",
			pillOpening: "正在打开",
			pillUnreachable: "无法连接",
			pillNotLoaded: "未加载",
			pillRetrying: "正在重试",
			pillClosed: "已关闭"
		},
		updateIndicator: {
			updateStatus: "Panel Assistant 更新",
			updatePrereleaseOn: "预发行版本更新已开启。",
			updatePrereleaseOff: "预发行版本更新已关闭。",
			updatePrereleaseDisabled: "在 HACS 设备页面的“已禁用的实体”中，打开“预发行版本”。在其设置中打开“已启用”，然后选择“更新”。出现“预发行版本”开关后，将其打开。",
			updatePrereleaseUnknown: "无法获取预发行版本更新状态。",
			updateOpenStore: "打开商店设置",
			updateOpenHacsDevice: "打开 HACS 设备",
			updateAvailable: "Panel Assistant {version} 可用",
			updateInstalling: "正在安装 Panel Assistant {version}…",
			updateCurrent: "当前版本为 {version}。",
			updateNotes: "发行说明",
			updateInstall: "安装…",
			updateRestartTitle: "重启 Home Assistant 以完成更新",
			updateRestartDetail: "已安装 {installed}，但在重启 Home Assistant 之前，仍将运行 {loaded}。",
			updateRestart: "重启…",
			updateRestartConfirm: "现在重启 Home Assistant？重启期间将无法使用。",
			updateRestartNow: "重启",
			updateCancel: "取消",
			updateRestartFailed: "Home Assistant 未能重启：{error}"
		},
		haInstall: {
			title: "在面板上安装 Panel Assistant",
			introduction: "用 USB 数据线将面板连接到此电脑。新窗口会查找面板并安装应用。",
			release: "版本",
			loading: "正在加载版本…",
			catalogError: "无法加载版本列表。",
			empty: "目前没有可用版本。请稍后重试。",
			choose: "推荐版本",
			otherVersions: "选择其他版本",
			testing: "测试版本",
			devBuild: "开发构建",
			retry: "重试",
			start: "继续",
			cancel: "取消",
			ready: "",
			unavailable: "安装程序不可用。请更新 Panel Assistant 后重试。",
			admin: "请让 Home Assistant 管理员安装面板。",
			waiting: "请在新窗口中继续。",
			preparing: "正在准备应用…",
			downloading: "正在准备应用…",
			verifying: "正在准备应用…",
			verified: "请在新窗口中继续。",
			installed: "Panel Assistant 已安装。请在为安装而打开的窗口中完成面板设置，然后关闭此标签页。",
			cancelled: "已取消。",
			popup_blocked: "浏览器阻止了新窗口。请允许此页面弹出窗口，然后点击“继续”。",
			invalid_request: "请先选择版本。",
			failed: "未能完成。请点击“继续”重试。"
		},
		installer: {
			title: "设置您的面板",
			preparing: "正在准备应用…",
			preparingSlow: "仍在准备应用。请保持 Home Assistant 标签页打开。",
			connectHeading: "连接您的面板",
			connectBody: "用 USB 数据线将面板连接到此电脑，然后点击“查找我的面板”。",
			usbDebugging: "必须在面板的开发者选项中开启 USB 调试。",
			usbDebuggingHelp: "如何开启",
			connect: "查找我的面板",
			allowHeading: "允许此电脑连接",
			allowBody: "请在面板上勾选“始终允许使用这台计算机进行调试”并点击“允许”，这样 Panel Assistant 以后无需数据线也能更新面板。",
			checkingPanel: "正在检查您的面板…",
			confirmHeading: "可以开始安装",
			confirmBody: "这会安装应用，并将其设为面板的主屏幕。Panel Assistant 不会移除或停用您的其他应用。",
			install: "安装",
			restartedDifferentVersion: "先前的一次安装尝试使用了另一个版本。那次尝试已搁置。",
			alreadyInstalledHeading: "已安装",
			alreadyInstalledBody: "您的面板上已有此版本。请继续完成设置；不会复制或重新安装任何内容。",
			continueSetup: "继续",
			progressHeading: "正在安装",
			stepCopying: "正在将应用复制到您的面板…",
			stepFinishingCopy: "正在完成复制…",
			stepInstalling: "正在安装…",
			stepStarting: "正在启动应用…",
			stepPermissions: "正在为应用提供运行所需的条件…",
			stepOpening: "正在打开面板设置…",
			stepWebView: "正在更新面板的浏览器引擎…",
			stepWebViewUpdated: "面板的浏览器引擎已是最新版本。",
			stepWebViewKept: "面板的浏览器引擎未作更改。",
			keepConnected: "请保持数据线连接，直到完成。",
			doneHeading: "已安装",
			doneOpening: "正在带您进入面板设置…",
			doneManual: "请在面板屏幕上完成设置。",
			openSetup: "打开面板设置",
			errorHeading: "未能完成",
			tryAgain: "重试",
			backToHa: "返回 Home Assistant",
			details: "技术支持详细信息",
			unsupported: "此浏览器无法与 USB 设备通信。请在电脑上使用 Chrome 或 Edge 打开此页面。",
			handoffFailure: "无法从 Home Assistant 获取应用。请返回 Home Assistant 重新开始。",
			noSelection: "未选择面板。请点击“查找我的面板”并从列表中选择，或尝试另一根数据线：有些线缆只能给面板供电，无法传输数据。",
			connectionTimeout: "面板未响应。请检查线缆是否插紧，或更换线缆：有些线缆能给面板供电，却无法传输数据。",
			disconnected: "面板已断开连接。请重新连接，等待面板启动后点击“重试”。",
			cancelled: "已取消。",
			pageClosed: "页面已关闭。",
			progress: "进度",
			installProgress: "安装进度",
			licenses: "第三方许可",
			doneAnotherHomeAssistant: "此面板当前已登录另一个 Home Assistant。请在面板上更改 Home Assistant 并登录，以将其连接到此处。",
			reconnectedHeading: "Panel Assistant 已能再次连接此面板",
			reconnectedBody: "此面板已安装应用，因此没有安装任何内容。Home Assistant 现在可以通过您的网络更新它。"
		},
		errors: {
			installErrorGeneric: "发生了错误。请保持面板连接，然后点击“重试”。",
			installErrorUsbBusy: "另一个应用正在使用 USB 连接。请关闭其他使用面板 USB 连接的应用，然后点击“重试”。",
			installErrorBusy: "面板正在进行另一项安装。请等待一分钟后重试。",
			installErrorStorage: "此浏览器无法保存进度。请允许此网站存储数据，然后重试。",
			installErrorTarget: "连接了另一个面板。请连接原来的面板后重试。",
			installErrorArtifact: "无法校验下载的应用。请返回 Home Assistant 重新开始。",
			installErrorNotClean: "此面板上已有该应用。请通过 Home Assistant 更新。",
			installErrorIncompatible: "此面板无法运行此版本的应用。",
			installErrorConnection: "与面板的连接已中断。请保持面板连接，然后点击“重试”。",
			installErrorHealth: "应用已安装，但尚未启动。请稍候再重试。",
			installErrorPermissions: "应用已安装，但无法确认其权限。可以放心重试：请保持面板连接，然后点击“重试”。"
		},
		journey: {
			version: "版本",
			connect: "连接",
			install: "安装",
			setup: "设置"
		},
		sidebarReason: {
			update: "更新",
			settings: "设置",
			recovery: "恢复",
			reboot: "系统重启"
		},
		support: {
			stopped: "已停止",
			cause: "原因",
			failedCheck: "检查未通过",
			error: "错误",
			release: "版本",
			panel: "面板",
			copied: "已复制",
			savedProgress: "已保存的进度",
			earlierCopy: "先前的副本",
			stagedCopy: "暂存的副本",
			setAside: "已搁置",
			alreadyInstalled: "已安装",
			permissions: "权限",
			setupAddress: "设置地址",
			setupHandover: "设置交接",
			displaySizing: "显示和文字大小",
			networkAdb: "网络 ADB",
			copiedDetail: "已发送 {bytes} 字节；正在等待面板确认",
			none: "无",
			setupMissing: "未找到；设置将在面板上继续",
			webview: "WebView"
		},
		allPanels: {
			menu: "菜单",
			allPanels: "所有面板",
			panelsGroup: "面板",
			tabOverview: "概览",
			tabSettings: "设置",
			tabLogs: "日志",
			logsCard: "面板日志",
			logsCardHelp: "所有面板共用一个日志目标和一个日志级别，包括以后添加的面板。日志目标设为“关闭”时，只有在“日志”标签页打开期间，才会实时显示日志行。",
			logsHelp: "关于面板日志",
			close: "关闭",
			descDestination: "每个面板发送日志的目的地。",
			descHost: "Syslog 服务器名称或地址，或完整的 HTTP URL。",
			descPort: "该服务器上的 Syslog 端口。",
			descAlso: "同时在 Home Assistant 中保留一份副本。",
			descAppLevel: "发送的应用消息的最低严重级别。",
			descSystemLevel: "发送的 Android 消息的最低严重级别。",
			destination: "目标",
			destinationOff: "关闭",
			destinationHomeAssistant: "Home Assistant 日志",
			destinationUdp: "Syslog (UDP)",
			destinationTcp: "Syslog (TCP)",
			destinationHttp: "HTTP",
			destinationSaved: "{endpoint} ({protocol})，保存在 {panel} 上",
			host: "主机或 HTTP URL",
			port: "端口",
			alsoHomeAssistant: "同时写入 Home Assistant 日志",
			appLevel: "应用日志级别",
			systemLevel: "系统日志级别",
			levelOff: "关闭",
			levelVerbose: "详细",
			levelDebug: "调试",
			levelInfo: "信息",
			levelWarning: "警告",
			levelError: "错误",
			levelFatal: "致命",
			saving: "正在保存…",
			saved: "已保存。发送日志的面板会重新连接，以应用新设置。",
			errorHost: "请输入主机或 HTTP URL。",
			errorSaved: "该已保存的目标已不可用。请选择其他目标。",
			errorInvalid: "请检查主机、URL 和端口。",
			errorFailed: "Panel Assistant 未保存此设置。请重试。",
			filterPanel: "面板",
			filterSource: "来源",
			filterPriority: "最低级别",
			sourceAll: "所有来源",
			sourceApp: "应用",
			sourceSystem: "系统",
			sourceConsole: "浏览器控制台",
			logsOff: "日志目标设为“关闭”时，只有在此标签页打开期间，才会实时显示日志行。要保留这些日志行，请在“设置”中选择一个目标。",
			logsNotConnected: "{panel} 未连接，因此目前不会发送日志。",
			logsNotOffered: "{panel} 上运行的应用不会向 Panel Assistant 发送其日志。",
			openSettings: "在设置中更改",
			logsHint: "Panel Assistant 自 Home Assistant 启动以来从各面板收到的日志行，按从新到旧排序，每个面板最多 500 行。这些日志不会保存。",
			logsEmpty: "暂无日志行。面板发送新日志行后，会显示在此处。",
			tabEntities: "实体筛选",
			tabProfiles: "配置文件",
			tabBackups: "备份",
			pause: "暂停",
			resume: "继续",
			clear: "清空",
			follow: "跟随新日志行",
			filterText: "筛选日志行",
			searchCard: "其他应用已知的面板",
			searchLabel: "在 Home Assistant 启动后查找这些面板",
			descSearch: "Home Assistant 启动 15 分钟后，且仅在其空闲时，Panel Assistant 会检查 Fully Kiosk、Shelly、ESPHome 和 Home Assistant Companion 应用已知的设备，并在“已发现”中列出其中的面板。此检查只运行一次，不会联系已添加的地址。打开“添加集成”时始终会进行此查找。",
			searchSaved: "已保存。",
			descriptions: "说明",
			gesturesCard: "手势",
			gestureAbout: "关于“{gesture}”手势",
			gestureNothing: "无操作",
			gestureAdd: "添加手势",
			gestureAddDesc: "Edges, two fingers, held corners and the wave. One-finger swipes and taps stay with the dashboard's cards. Fixed on every panel: bottom edge swipe up (navigation bar), seven taps top-left (unlock) and touch to wake.",
			gestureChoose: "选择…",
			gestureRunsInHa: "在 Home Assistant 中运行，并附带此面板的名称和所在区域。",
			gestureHelpHa: "脚本、自动化、区域操作和手势事件均在 Home Assistant 中处理，并附带面板名称、所在区域和所用手势。因此，同一个选项适用于每个房间。",
			gestureDiffers: "有差异",
			gestureDiffersLine: "{panel}：{action}。",
			gestureReset: "重置",
			gestureResetLabel: "将 {panel} 上的“{gesture}”手势重置为“所有面板”中的设置",
			gestureSaved: "已保存。已连接的面板会立即应用，其他面板会在下次连接时应用。",
			gestureResetDone: "已重置。该面板重新使用“所有面板”中的设置。",
			gestureErrorPanel: "该面板未连接，暂时无法重置其单独设置。",
			gestureErrorRefused: "面板未重置其单独设置。请重试。",
			gestureTriggerEdgeTop: "从顶部边缘向下滑动",
			gestureDescEdgeTop: "从距顶部边缘不超过 24 dp 的位置向下滑动。",
			gestureTriggerEdgeLeft: "从左侧边缘向内滑动",
			gestureDescEdgeLeft: "用一根手指从左侧边缘向内滑动。",
			gestureTriggerEdgeRight: "从右侧边缘向内滑动",
			gestureDescEdgeRight: "用一根手指从右侧边缘向内滑动。",
			gestureTriggerTwoLeft: "双指向左滑动",
			gestureDescTwoLeft: "可在仪表盘上的任意位置操作。",
			gestureTriggerTwoRight: "双指向右滑动",
			gestureDescTwoRight: "可在仪表盘上的任意位置操作。",
			gestureTriggerTwoUp: "双指向上滑动",
			gestureDescTwoUp: "可在仪表盘上的任意位置操作。",
			gestureTriggerTwoDown: "双指向下滑动",
			gestureDescTwoDown: "可在仪表盘上的任意位置操作。",
			gestureTriggerTwoDoubleTap: "双指双击",
			gestureDescTwoDoubleTap: "可在仪表盘上的任意位置操作。",
			gestureTriggerHoldTopLeft: "按住左上角",
			gestureDescHoldTopLeft: "按住约一秒。快速点按此处七次仍可解锁仪表盘。",
			gestureTriggerHoldTopRight: "按住右上角",
			gestureDescHoldTopRight: "按住约一秒。",
			gestureTriggerHoldBottomLeft: "按住左下角",
			gestureDescHoldBottomLeft: "按住约一秒。",
			gestureTriggerHoldBottomRight: "按住右下角",
			gestureDescHoldBottomRight: "按住约一秒。",
			gestureTriggerWave: "熄屏时挥手",
			gestureDescWave: "屏幕关闭时，在面板前挥手。仅适用于带有接近传感器的面板。",
			gestureGroupNavigation: "导航",
			gestureGroupDashboards: "仪表盘",
			gestureGroupScreen: "屏幕",
			gestureGroupPanel: "面板",
			gestureGroupCameras: "摄像头",
			gestureGroupAssist: "Assist",
			gestureGroupScripts: "脚本",
			gestureGroupAutomations: "自动化",
			gestureGroupArea: "此面板所在的区域",
			gestureGroupHomeAssistant: "Home Assistant",
			gestureGroupMedia: "媒体",
			gestureTargetDashboards: "打开 {name}",
			gestureTargetCameras: "显示 {name}",
			gestureTargetScripts: "运行 {name}",
			gestureTargetAutomations: "触发 {name}",
			gestureActionBack: "返回",
			gestureActionNextView: "下一个视图",
			gestureActionPreviousView: "上一个视图",
			gestureActionDefaultDashboard: "默认仪表盘",
			gestureActionReload: "重新加载页面",
			gestureActionSearch: "快速搜索",
			gestureActionWake: "唤醒屏幕",
			gestureActionScreenOff: "关闭屏幕",
			gestureActionScreensaver: "启动或停止屏保",
			gestureActionBrightnessUp: "调高亮度",
			gestureActionBrightnessDown: "调低亮度",
			gestureActionNavbar: "显示导航栏",
			gestureActionSettings: "打开面板设置",
			gestureActionLauncher: "应用启动器",
			gestureActionLock: "锁定或解锁仪表盘",
			gestureActionGuide: "显示手势指南",
			gestureActionAssist: "启动 Assist",
			gestureActionAssistStop: "停止 Assist",
			gestureActionAreaLightsOff: "关闭此区域的灯",
			gestureActionAreaLightsOn: "打开此区域的灯",
			gestureActionEvent: "发送手势事件",
			gestureActionPlayPause: "播放或暂停此面板的媒体"
		},
		entityFilter: /* @__PURE__ */ JSON.parse("{\"liveUnavailable\":\"实时更新不可用。显示的数据可能已过时。请重新加载以重新连接。\",\"prototype\":\"Development\",\"notice\":\"v1.1 development. Each manual choice is stored in the authoritative dashboard document immediately. Stored choices do not change panel entity filters. Earlier preview choices are not imported.\",\"about\":\"关于已保存的选择\",\"details\":\"仪表盘详情\",\"title\":\"服务器端实体筛选\",\"dashboard\":\"仪表盘\",\"findings\":\"分析结果\",\"findingsHelp\":\"“标记为已审阅”记录你已审阅此视图中这种类型的分析结果。“批准”会将选择器展开得到的有限实体列表保存到仪表盘数据中。“恢复”会移除审阅标记，并撤销对这个选择器的批准。面板的实体筛选规则保持不变。\",\"noFindings\":\"本次分析没有任何发现。这无法证明已涵盖仪表盘可能读取的每个实体。\",\"entities\":\"实体\",\"search\":\"搜索此页\",\"entityId\":\"实体 ID\",\"addPin\":\"固定实体\",\"entitiesHelp\":\"每次更改模式都会立即保存。“自动”会清除手动固定或排除设置。“固定”会保存纳入设置，“排除”会保存排除设置。勾选多个实体即可一次更改，翻页后仍会保留选中的实体。只要 Home Assistant 已知实体 ID，就能固定该实体，即使它当前没有状态。搜索只筛选当前页。\",\"noEntities\":\"没有匹配的实体。\",\"previous\":\"上一页\",\"next\":\"下一页\",\"automatic\":\"自动\",\"pinned\":\"固定\",\"excluded\":\"排除\",\"invalidEntity\":\"请输入小写的实体 ID，例如 light.kitchen，最多 255 个字符。\",\"conflict\":\"已保存的选择已在其他位置更改。请重新加载仪表盘，再选择操作。\",\"unknownDashboard\":\"此仪表盘已不可用。请重新加载仪表盘列表。\",\"confirmationRequired\":\"排除实体需要当前的仪表盘分析。如果仪表盘引用了此实体，还需要对此次排除作出确认。请重新加载后再试。\",\"unavailable\":\"当前的仪表盘分析不可用，无法保存排除项或选择器批准。请重新加载，以刷新可用数据。\",\"invalidEdit\":\"Panel Assistant 拒绝保存这一选择。请检查后重试。\",\"failed\":\"Panel Assistant 无法完成此请求。请重新加载后再试。\",\"excludeConfirm\":\"已保存的仪表盘引用了 {entity}。要为此实体保存排除项吗？面板的实体筛选规则保持不变。\",\"loading\":\"正在加载已保存的仪表盘数据…\",\"noDashboards\":\"没有可用的仪表盘。\",\"saving\":\"正在保存选择…\",\"saved\":\"已保存手动选择。面板的实体筛选规则保持不变。\",\"configReference\":\"仪表盘引用\",\"candidate\":\"候选实体\",\"manual\":\"已保存的手动选择\",\"modeFor\":\"{entity} 的模式\",\"page\":\"第 {first}–{last} 项，共 {total} 项\",\"summary\":\"仪表盘引用：{static} · 候选实体：{candidates} · 已保存的固定项：{pins} · 已保存的排除项：{exclusions}\",\"analyzedAt\":\"分析时间：{time} · 修订版本：{revision}\",\"notAnalyzed\":\"尚未分析此仪表盘。\",\"findingSource\":\"视图：{view} · {source}\",\"findingSize\":\"数量：{size}\",\"findingLimit\":\"数量：{size} · 上限：{limit}\",\"reload\":\"重新加载\",\"snapshotChanged\":\"翻页时仪表盘数据发生了变化。请重新加载后再继续。\",\"staleIncarnation\":\"此仪表盘已被替换。请重新加载，再选择操作。\",\"unknownEntity\":\"Home Assistant 无法识别此实体 ID。选择“固定”或“排除”需要实体具有当前状态，或已在实体注册表中登记。\",\"storageError\":\"Panel Assistant 无法确认保存结果。请重新加载，检查已保存的选择。\",\"unauthorized\":\"需要管理员权限。恢复访问权限后请重新加载。\",\"observed\":\"已观察\",\"refreshed\":\"已重新加载保存的仪表盘数据。面板的实体筛选规则保持不变。\",\"findingAcknowledge\":\"标记为已审阅\",\"findingAccept\":\"批准\",\"findingRestore\":\"恢复\",\"findingAcknowledged\":\"已审阅\",\"findingAccepted\":\"已批准\",\"findingStale\":\"批准已过时\",\"findingAbsent\":\"已不存在\",\"findingPending\":\"未保存决策\",\"findingAcceptConfirm\":\"要保存对这个选择器所选实体的批准吗（共 {size} 个，{source}）？这会更改已保存的仪表盘数据。面板的实体筛选规则保持不变。\",\"findingSaved\":\"已保存对此分析结果作出的决定。面板的实体筛选规则保持不变。\",\"findingChanged\":\"此分析结果已更改或不可用。请重新加载，再选择操作。\",\"findingNotAcceptable\":\"无法批准此分析结果。请重新加载以查看当前的分析。\",\"findingConfirmationRequired\":\"批准需要当前的仪表盘分析及对应的当前确认。请重新加载后再试。\",\"retiredTitle\":\"已归档的仪表盘\",\"retiredLoad\":\"载入归档文档目录\",\"retiredHelp\":\"查看历史固定项。沿用这些固定项会将其添加到同一仪表盘的当前文档中，当前的排除项仍优先。归档的排除项和针对分析结果作出的决定不会复制。面板的实体筛选规则保持不变。\",\"retiredEmpty\":\"没有归档文档。\",\"retiredInspect\":\"查看固定项\",\"retiredAt\":\"归档时间：{time} · 实例：{incarnation}\",\"retiredCounts\":\"归档固定项：{pins} · 归档排除项：{exclusions}\",\"retiredNoPins\":\"此归档文档没有固定项。\",\"retiredAdopt\":\"沿用归档固定项\",\"retiredTargetRequired\":\"选择此仪表盘的当前文档，以沿用其归档固定项。\",\"retiredConfirm\":\"要将仪表盘 {dashboard}（{incarnation}）的所有归档固定项（共 {pins} 个）沿用到其当前文档吗？当前的排除项仍优先。归档的排除项和针对分析结果作出的决定不会复制。面板的实体筛选规则保持不变。\",\"retiredSaved\":\"已保存 {added} 个固定项。{already} 项已固定。因当前排除规则跳过 {skipped} 项。面板的实体筛选规则保持不变。\",\"retiredNotFound\":\"此归档文档已不可用。请重新载入归档文档目录。\",\"retirementPending\":\"归档尚未完成，暂时无法沿用固定项。请在归档完成后重新加载。\",\"retiredInvalid\":\"无法验证此归档文档，无法沿用其中的固定项。\",\"retiredAttribution\":\"历史选择：{mode} · {actor} · {time}\",\"activateExclusion\":\"启用排除项\",\"inactiveLabel\":\"未启用的排除项 · {reason} · {time}\",\"inactiveUnknown\":\"未启用的排除项 · 详情不可用\",\"inactivePanelConflict\":\"与面板冲突\",\"inactivePreviouslyServed\":\"此面板此前已由服务器提供服务\",\"inactiveUnverifiedImport\":\"导入的排除项需要审阅\",\"inactiveConfirm\":\"要启用仪表盘 {dashboard} 中实体 {entity} 的未启用排除项吗？历史原因：{reason} · {time}。{impact} 启用后会移除此实体当前的固定项（如果有），并将此排除项保存为已启用。面板的实体筛选规则保持不变。\",\"inactiveStaticImpact\":\"当前的仪表盘配置引用了此实体。启用后会将此引用排除在已保存的仪表盘数据之外。\",\"inactiveSaved\":\"排除项已启用并保存。面板的实体筛选规则保持不变。\",\"inactiveChanged\":\"此未启用的排除项已更改或不可用。请重新加载后再启用。\",\"inactiveConfirmationRequired\":\"启用需要当前的未启用排除选择和仪表盘确认。请重新加载后再试。\",\"inactiveCount\":\"未启用的排除项：{count}\",\"retiredRemove\":\"删除归档记录\",\"retiredRemoveHelp\":\"永久删除此归档记录。当前仪表盘和面板的实体筛选规则保持不变。\",\"retiredRemoveConfirm\":\"要永久删除仪表盘 {dashboard} 的归档记录（实例 {incarnation}）吗？其中保存的实体固定项、排除项以及针对分析结果作出的选择都将被删除。此操作无法撤销。当前仪表盘和面板的实体筛选规则保持不变。\",\"retiredRemoved\":\"归档记录已删除。\",\"retiredRemovalMarker\":\"删除待完成 · {actor} · {time}\",\"retiredRemoveRetry\":\"重试删除\",\"retiredRemovalPending\":\"此归档记录的删除操作尚未完成。请重新加载，载入目录，然后选择“重试删除”。目前无法查看或沿用归档的实体固定项。\",\"statusUnavailable\":\"不可用\",\"documentTitle\":\"仪表盘标题：{title}\",\"documentKey\":\"仪表盘键：{key}\",\"registrationStatus\":\"注册状态：{status}\",\"registrationRegistered\":\"已注册\",\"registrationMissing\":\"缺失\",\"registrationReplaced\":\"已替换\",\"observedCount\":\"已保留的观察记录：{count}\",\"clearObserved\":\"清除学习所得的观察记录\",\"clearObservedConfirm\":\"要清除仪表盘 {dashboard} 通过学习获得的全部观察记录（共 {count} 条）吗？原始诊断数据和手动选择将保留。此操作无法撤销。面板的实体筛选规则保持不变。\",\"observedCleared\":\"学习获得的观察记录已清除。原始诊断数据和手动选择已保留。面板的实体筛选规则保持不变。\",\"reportDay\":\"报告日 {day}\",\"lastChange\":\"文档中的实体集合上次变更：{time} · 新增 {added} 项 · 移除 {removed} 项 · {reasons}\",\"discoveryTitle\":\"如何发现实体\",\"discoveryHelp\":\"Panel Assistant 从三个来源发现此仪表盘使用的实体。每一行都显示对应来源最近一次发现实体的时间。\",\"discoveryServer\":\"仪表盘配置：上次读取时间为 {time}，共找到 {count} 个实体。保存仪表盘时会读取配置，且至少每小时读取一次。\",\"discoveryServerNever\":\"仪表盘配置：尚未读取。\",\"discoveryPanel\":\"面板报告：面板共报告了 {count} 个实体，最近一次报告时间为 {time}。有 {added} 个实体因面板需要而自动纳入筛选，有 {outside} 个实体不在筛选范围内。\",\"discoveryPanelNone\":\"面板报告：过去 30 天内，没有面板为此仪表盘提交报告。\",\"discoveryBrowser\":\"仪表盘编辑器和浏览器：共观察到 {count} 个实体，最近一次观察时间为 {time}。其中 {outside} 个不在筛选范围内。\",\"discoveryBrowserNone\":\"仪表盘编辑器和浏览器：未监测。Panel Assistant 不会向 Home Assistant 的页面添加脚本，因此在编辑仪表盘时不会观察到实体。保存仪表盘后，会启动上述配置读取。\",\"lastChangeUnavailable\":\"文档中的实体集合上次变更：{status}\",\"coverageStatus\":\"覆盖状态：{status}\",\"coverageUnqualified\":\"未获验证\",\"panelConvergence\":\"面板状态一致性：{status}\",\"bulkPin\":\"固定所选实体\",\"bulkAutomatic\":\"将所选实体设为自动\",\"bulkExclude\":\"排除所选实体\",\"bulkSelectFirst\":\"请先选择至少一个实体。\",\"bulkInactive\":\"所选实体中有 {count} 个实体的排除项尚未激活。请在各自所在行激活排除项，或取消勾选该实体。\",\"bulkExcludeConfirmOne\":\"要为选中的 {count} 个实体保存排除项吗？面板的实体筛选规则保持不变。\",\"bulkExcludeConfirmOther\":\"要为选中的 {count} 个实体保存排除项吗？面板的实体筛选规则保持不变。\",\"bulkExcludeReferenced\":\"已保存的仪表盘引用了其中 {count} 个实体。\",\"bulkSaved\":\"本次操作共涉及 {requested} 项手动设置，其中 {changed} 项已在同一次编辑中更改并保存。面板的实体筛选规则保持不变。\",\"bulkSavedSkippedOne\":\"本次操作共涉及 {requested} 项手动设置，其中 {changed} 项已在同一次编辑中更改并保存。Home Assistant 中没有与另外 1 行名称对应的实体，该行保持原样。面板的实体筛选规则保持不变。\",\"bulkSavedSkippedOther\":\"本次操作共涉及 {requested} 项手动设置，其中 {changed} 项已在同一次编辑中更改并保存。Home Assistant 中没有与另外 {skipped} 行名称对应的实体，这些行保持原样。面板的实体筛选规则保持不变。\",\"selectedNone\":\"未选择实体\",\"selectedOne\":\"已选择 {count} 个实体\",\"selectedOther\":\"已选择 {count} 个实体\",\"selectPage\":\"选择当前显示的所有实体\",\"selectEntity\":\"选择 {entity}\",\"columnEntity\":\"实体\",\"columnChanges\":\"变化\",\"columnBytes\":\"数据量\",\"columnPeriod\":\"最近 1 小时 / 最近 24 小时\",\"columnReason\":\"列出原因\",\"columnLastRead\":\"上次读取\",\"columnMode\":\"模式\",\"notRecorded\":\"未记录\",\"volumeNote\":\"“变化”和“数据量”来自 Home Assistant 的记录器。这两列显示最近 1 小时和最近 24 小时内记录的实体状态变化，以及这些变化所含的状态和属性的数据量。这些数值用于估算订阅该实体的面板会收到的更新次数和数据量。按数值高低划分，绿色、琥珀色和红色分别标记此仪表盘中最低、中间和最高的三分之一实体。重新加载可读取较新的数值。Home Assistant 每五分钟最多计算一次。\",\"volumeUnavailable\":\"Home Assistant 的记录器未运行，因此“变化”和“数据量”列中不显示数值。\",\"lastReadReportDay\":\"上次读取：{day}\"}"),
		profiles: /* @__PURE__ */ JSON.parse("{\"title\":\"硬件配置文件\",\"note\":\"保存共享配置后，已分配的面板会自动更新。离线面板会在重新连接时更新。预置配置保持不变；如需自定义，请编辑副本。如需恢复面板，请使用下方的“迁移和恢复”部分。\",\"about\":\"关于硬件配置文件\",\"library\":\"配置与修订历史\",\"librarySize\":\"已存储的 YAML：{size}\",\"delete\":\"删除修订版本\",\"deleteConfirm\":\"要从 Home Assistant 的配置库中永久删除“{profile}”的此修订版本吗？面板上的副本会保留。面板恢复时可能仍需要库中的副本。\",\"deleted\":\"已从库中删除修订版本。\",\"new\":\"新建配置文件\",\"fork\":\"编辑副本\",\"discard\":\"放弃编辑\",\"yaml\":\"配置文件 YAML（粘贴 YAML 以导入）\",\"save\":\"保存配置\",\"target\":\"目标面板\",\"inspect\":\"刷新面板状态\",\"preview\":\"针对面板验证\",\"deliver\":\"发送到面板\",\"panelProfiles\":\"此面板上的配置文件\",\"capture\":\"将面板上的版本复制到库\",\"activate\":\"激活库中的版本（重启应用）\",\"chooseProfile\":\"选择配置或修订版本\",\"choosePanel\":\"选择面板\",\"stock\":\"预置\",\"custom\":\"自定义\",\"offline\":\"离线\",\"stockHelp\":\"预置版本保持不变。编辑后将保存为自定义版本。\",\"customHelp\":\"编辑最新修订版本会更新所有使用该配置的面板。保存时会保留面板可能仍需要的旧修订版本。\",\"unsaved\":\"有未保存的编辑。点击「检查」可测试这些更改，无需保存。保存共享配置文件会更新使用该配置文件的面板。\",\"keepDraft\":\"选择其他配置前，请先保存或放弃修改。\",\"forkHelp\":\"编辑并保存独立的自定义配置。使用原配置的面板会保持当前配置。\",\"failed\":\"操作失败。请刷新后重试。\",\"working\":\"正在处理…\",\"saved\":\"配置已保存到库中。\",\"refreshed\":\"面板状态已刷新。\",\"validated\":\"已收到验证结果。发送前请查看详情。\",\"delivered\":\"版本已发送。面板当前使用的配置文件保持不变。\",\"activationRequested\":\"已请求激活。应用重启后，请刷新状态以核实当前激活的版本。\",\"refused\":\"面板未完成此操作。请查看详情。\",\"activationState\":\"激活状态\",\"active\":\"当前激活的配置文件\",\"reportedProfile\":\"面板报告的配置文件\",\"reload\":\"重新加载库和分配\",\"profileType\":\"内置面板类型\",\"chooseType\":\"选择面板类型\",\"assignType\":\"将配置用作此类型的共享默认配置\",\"clearType\":\"清除类型共享默认值\",\"assignPanel\":\"对此面板使用该配置\",\"clearPanel\":\"清除面板覆盖项\",\"storedAssignments\":\"已保存的分配（面板覆盖项优先）\",\"desired\":\"目标配置\",\"assignmentSaved\":\"分配已保存。已分配的面板会自动更新。\",\"offlineDesired\":\"面板离线。已保存的分配仍会保留，并在重新连接时应用。目前尚未确认正在运行的配置。\",\"reconcile\":\"将已分配的修订版传送至此面板\",\"reconcileResult\":\"已收到传送结果。已分配的面板也会自动更新；请查看下方已确认的运行状态。\",\"migrate\":\"将面板清单复制到库\",\"migration\":\"刷新复制回执\",\"migrationComplete\":\"已完成所导出清单的复制。\",\"migrationIncomplete\":\"复制不完整。保留的本地修订版和恢复引用列于下方。\",\"migrationBound\":\"采集会保留原始修订版本和恢复引用。生效设置相同的配置可以合并为一个托管配置。此记录并非完整备份，也不代表可以删除面板上的原始配置。\",\"noMigration\":\"此面板没有清单复制回执。\",\"recovery\":\"保留的恢复字节\",\"chooseRecovery\":\"选择版本\",\"recoveryHelp\":\"恢复字节与库中可用的配置分开保存。导出会原样保留已保存的 YAML；不会验证、分配或启用它。\",\"export\":\"原样导出恢复 YAML\",\"exported\":\"已原样导出恢复 YAML。\",\"storageLoading\":\"正在加载配置存储…\",\"storageReady\":\"配置存储可写。\",\"storageReadOnly\":\"配置文件存储为只读。无法保存或分配配置文件，但仍可查看和检查。\",\"storageUnreadable\":\"无法读取配置存储。中央更改已禁用。显示的内置配置不代表库为空且运行正常。请在恢复存储后重新加载。\",\"conflict\":\"库已更改。草稿已保留，分配已刷新。请查看当前状态，然后明确重试所需操作。\",\"selection\":\"面板的配置文件选择\",\"stateAssigned\":\"已分配修订版\",\"stateUnassigned\":\"未分配\",\"stateAmbiguous\":\"分配不明确：匹配了多个面板类型或默认值。请检查匹配的类型和共享默认值；如有需要，请明确设置单个面板覆盖项。\",\"statePending\":\"等待自动更新配置\",\"stateDelivered\":\"修订版已传送；激活状态未变\",\"stateRefused\":\"传送被拒绝\",\"assignmentChanged\":\"传送期间分配发生了更改。已完成的传送保留于下方。当前分配已刷新；请先查看，再明确重试。\",\"validate\":\"验证\",\"validating\":\"正在验证 YAML…\",\"validationNeedsPanel\":\"检查需要已连接的面板。请在「用于检查的面板」中选择一个。\",\"valid\":\"配置文件有效。\",\"incompatible\":\"配置文件不兼容；请修复报告的问题。\",\"invalidProfile\":\"配置文件无效\",\"noIssues\":\"验证未发现问题。\",\"notValidated\":\"尚未检查。点击「检查」可在面板上测试此 YAML，无需保存。\",\"yamlChanged\":\"YAML 已更改。请先检查再保存。\",\"yamlChangedIssue\":\"YAML 已更改。请重新检查以更新问题列表。\",\"lineColumn\":\"第 {line} 行，第 {column} 列\",\"deliverSection\":\"面板工具\",\"assignSection\":\"类型共享默认值\",\"assignHelp\":\"对匹配同一预置类型的面板使用一个共享配置。保存修改后，所有使用该配置的面板会自动更新。\",\"panelOverrideSection\":\"为单个面板使用不同的配置文件\",\"panelOverrideHelp\":\"任何面板都可以使用其他完整配置。请在“面板工具”中选择目标，然后设置单独配置。清除后会恢复使用此类型的共享默认配置。\",\"effectiveTypeDefault\":\"实际来源：类型共享默认值\",\"effectivePanelOverride\":\"实际来源：单个面板覆盖项\",\"effectiveUnassigned\":\"实际来源：未分配\",\"effectiveAmbiguous\":\"实际来源：尚未明确匹配的类型\",\"effectiveUnavailable\":\"实际来源：尚未重新确定\",\"selectAuto\":\"使用自动选择\",\"rollback\":\"回退配置文件\",\"selectAutoConfirm\":\"要在 {panel} 上自动选择配置文件吗？面板应用可能会重启。\",\"rollbackConfirm\":\"要将 {panel} 回退到上一个已知可用的配置文件吗？面板应用可能会重启。\",\"automaticRecoveryUncertain\":\"此面板不会报告自动选择将使用哪个配置文件。Panel Assistant 的默认配置文件可能会替换面板所选的配置文件。\",\"centralRecoveryManaged\":\"中央分配或默认配置文件策略可能优先于此恢复操作。\",\"recoverySection\":\"迁移和恢复\",\"validationTitle\":\"验证\",\"comparedActive\":\"与当前激活的配置文件比较\",\"comparePending\":\"检查当前 YAML 后，即可与正在使用的配置文件比较。\",\"compareNoChanges\":\"与当前激活的配置文件相比，无语义变化。\",\"compareUnset\":\"（未设置）\",\"saveFollowers\":\"保存会自动更新 {count} 个使用该配置的面板。离线面板会在重新连接时更新。\",\"saveProfile\":\"保存会创建此共享配置的下一个修订版本。使用该配置的面板会自动更新。\",\"copyHelp\":\"这是独立副本。使用原配置的面板会保持当前配置。\",\"openProfileFirst\":\"编辑器中未打开此配置文件。请重新选择后再发送。\",\"saveNew\":\"保存后会添加一个新的自定义配置文件。\",\"sharedReplaced\":\"自你打开以来，他人已更改或删除此配置文件。使用「编辑副本」可将你的更改保存为新配置文件，或使用「放弃编辑」加载当前版本。\",\"copyNeedsChange\":\"此 YAML 已作为自定义配置存在。请先修改副本再保存；现有配置及使用这些配置的面板保持不变。\",\"revisionHistory\":\"旧修订版本（只读）；如需单独使用，请编辑副本。\",\"followingSection\":\"配置自动更新\",\"followingHelp\":\"随附配置文件会自动跟随发行版更新。共享配置文件会跟随已保存的编辑。此处仅列出等待中或需要处理的面板。\",\"desiredRevision\":\"目标修订版本\",\"appliedRevision\":\"已确认运行的修订版本\",\"stateOffline\":\"等待面板重新连接\",\"stateApplying\":\"正在应用配置\",\"stateApplied\":\"已应用\",\"stateRejected\":\"配置被拒绝；已保留上次正常工作的配置\",\"stateRolledBack\":\"配置已回滚；已保留上次正常工作的配置\",\"stateUnsupported\":\"要使用自动配置文件功能，需更新面板应用\",\"stateError\":\"配置更新失败\",\"stateUnknown\":\"尚未确认\",\"noFollowers\":\"没有可用的面板。\",\"discoveryActive\":\"配置中的发现规则已启用。\",\"discoveryPending\":\"配置中的发现规则正在等待启动。\",\"discoveryFailed\":\"部分配置发现规则未能启动。\",\"discoverySection\":\"设备发现\",\"migrationGroups\":\"生效设置相同的配置会共享一个配置。原始修订版本和名称仍保留在记录中。\",\"sourceRevisions\":\"原始修订版本\",\"savedFollowing\":\"配置已保存。使用该配置的面板会自动更新。\",\"historical\":\"旧修订版本\",\"editingShared\":\"正在编辑共享配置\",\"fleetHelp\":\"先查看面板报告的配置文件及其已保存的分配。关闭开关可浏览库中的其余配置文件。\",\"fleetReading\":\"正在读取面板的配置文件…\",\"fleetUnknown\":\"无法读取部分面板。它们当前使用的配置文件未知。\",\"fleetEmpty\":\"没有面板报告或分配了库中匹配的配置文件。关闭开关可浏览所有配置文件，或使用面板工具将面板上的修订版复制到库中。\",\"fleetOnlyOnPanel\":\"此确切修订版仅存在于面板上。请使用面板工具将其复制到库中。\",\"fleetCount\":\"报告此配置文件的面板数：{count}\",\"usageSection\":\"此配置文件的使用情况\",\"usageHelp\":\"面板报告的配置文件和已保存的分配分别显示。仅硬件匹配并不表示正在使用该配置文件。\",\"usageNone\":\"没有面板报告使用此配置文件。\",\"usageFollowing\":\"跟随此配置文件\",\"usageLastObserved\":\"上次观察到的配置文件；当前使用情况尚未确认\",\"updatesSummary\":\"已启用的面板：{enrolled}/{total} · 已是最新：{current} · 等待中：{waiting} · 需要处理：{attention}\",\"updateSource\":\"更新来源\",\"sourceSupplied\":\"自动使用随附配置文件\",\"sourceType\":\"共享类型默认配置\",\"sourcePanel\":\"单个面板覆盖配置\",\"sourceAssigned\":\"已保存的分配\",\"sourceNotEnrolled\":\"未启用自动更新\",\"stateCurrent\":\"已是最新\",\"runningUnknown\":\"运行中的配置文件尚未确认\",\"updateTarget\":\"更新目标\",\"stateNotEnrolled\":\"未启用自动更新\",\"effectiveSupplied\":\"实际来源：随附的自动默认配置\",\"viewFleetOnly\":\"仅显示面板使用的配置文件\",\"panelsSection\":\"你的面板\",\"panelsHelp\":\"面板会自动使用与其硬件对应的配置文件，除非你在此选择其他配置文件。\",\"panelsCount\":\"{count} 个面板\",\"panelsAttention\":\"{count} 个需要关注\",\"panelsOffline\":\"{count} 个离线\",\"columnPanel\":\"面板\",\"columnProfile\":\"配置文件\",\"columnState\":\"状态\",\"profileFor\":\"{panel} 的配置文件\",\"automatic\":\"自动\",\"automaticNamed\":\"自动 · {profile}\",\"everyType\":\"{profile} · 所有 {type} 面板\",\"stateUpToDate\":\"已是最新\",\"stateRunning\":\"正在使用\",\"offlineShort\":\"离线\",\"updatesOnReconnect\":\"面板重新连接后更新\",\"keptLastWorking\":\"已保留上一个可用的配置文件\",\"sendAgain\":\"重新发送\",\"editSection\":\"编辑配置文件\",\"profileMenu\":\"配置文件\",\"groupUsed\":\"你的面板正在使用的配置文件\",\"groupEarlier\":\"{profile} 的旧版本\",\"groupCustom\":\"其他自定义配置文件\",\"groupSupplied\":\"其他预置配置文件\",\"readOnlyVersion\":\"版本 {label}（只读）\",\"usedBy\":\"使用此配置文件的面板：{panels}。\",\"yamlLines\":\"配置文件 YAML · {count} 行\",\"openFull\":\"全窗口打开\",\"closeFull\":\"关闭全窗口\",\"grip\":\"拖动以显示更多行\",\"deleteVersion\":\"删除此版本…\",\"checkSection\":\"在面板上检查\",\"checkOn\":\"用于检查的面板\",\"check\":\"检查\",\"checkHelp\":\"面板会测试此配置文件，不会保存或使用它。\",\"sendSection\":\"发送\",\"saveNothing\":\"目前没有要保存的内容。\",\"tryOn\":\"在 {panel} 上试用\",\"tryOnHelp\":\"将 {panel} 切换到此配置文件。其他面板会保留原配置文件。可在「你的面板」中切换回原配置文件。\",\"tryNeedsSave\":\"请先保存配置文件。\",\"useForType\":\"用于所有 {type} 面板\",\"useForTypeHelp\":\"使用自动配置的同类硬件面板会切换到此配置文件。你已单独选择配置文件的面板会保留原配置。\",\"stopForType\":\"停止用于所有 {type} 面板\",\"stopForTypeHelp\":\"这些面板将恢复使用自动选择的配置文件。\",\"noType\":\"打开一个配置文件，即可将它用于所有对应硬件的面板。\",\"toolsSub\":\"· 查看单个面板上安装的配置\",\"toolsPanel\":\"面板\",\"refresh\":\"刷新\",\"installedNone\":\"此面板上没有正在使用或与其硬件匹配的配置文件。\",\"installedOffline\":\"{panel} 已离线。\",\"installedReading\":\"正在读取 {panel}…\",\"chipRunning\":\"正在使用\",\"chipSwitching\":\"正在切换\",\"chipLastRunning\":\"上次报告时正在使用\",\"chipLastSwitching\":\"上次报告时正在切换\",\"rowAuto\":\"为此硬件自动选择\",\"rowPinned\":\"为此面板选择\",\"rowMatches\":\"与此硬件匹配\",\"copyToLibrary\":\"复制到配置文件库\",\"useThis\":\"使用此配置文件\",\"matchedOn\":\"匹配依据：{predicates}\",\"matchPredicate\":\"{field}，{actual}（规则：{operator}“{value}”）\",\"matchProductName\":\"产品名称\",\"matchModel\":\"型号\",\"matchDevice\":\"设备\",\"matchEquals\":\"等于\",\"matchStartsWith\":\"开头为\",\"matchContains\":\"包含\",\"panelFacts\":\"此面板报告的产品名称为 {product}、型号为 {model}、设备为 {device}。这些信息用于匹配预置配置文件。\",\"lastReply\":\"面板的最新回复\",\"recoveryTitle\":\"恢复\",\"recoverySub\":\"· 当面板配置文件出现问题时\",\"recoveryFor\":\"适用于在「用于检查的面板」和「面板工具」中选定的 {panel}。执行每项恢复操作都可能重启面板应用。\",\"goAutomatic\":\"恢复自动选择\",\"rollBackLast\":\"回退到上一个可用的配置文件\",\"previousVersions\":\"历史版本\",\"openInEditor\":\"在编辑器中打开\",\"previousHelp\":\"在「编辑配置文件」中将此版本打开为新的未保存配置文件。保存前不会发生任何更改。\",\"openedCopy\":\"已打开为新的未保存配置文件。保存前不会发生任何更改。\",\"runsProfile\":\"正在使用 {profile}\",\"lastRanProfile\":\"上次报告时正在使用 {profile}\",\"rowSelected\":\"已为此面板选择，尚未使用\",\"chooseTypeHelp\":\"选择此自定义配置文件适用的硬件。\"}"),
		backups: {
			reclaimPending: "正在等待清理面板备份。",
			reclaimCompleted: "面板备份清理已完成。",
			reclaimRetained: "本地备份文件已保留在面板上。",
			reclaimFailed: "未能完成面板备份清理。",
			reclaimBytes: "已在面板上释放 {size} 空间。",
			reclaimBusy: "面板正忙。",
			reclaimOffline: "面板已离线。",
			reclaimUnsupported: "此版本的面板应用不支持清理。",
			reclaimChanged: "本地备份在清理前发生了变化。",
			reclaimLocalRecovery: "面板仍需要本地恢复副本。",
			reclaimAmbiguous: "无法验证本地备份。",
			reclaimDeleteFailed: "面板无法删除本地备份。",
			reclaimCentralUnavailable: "无法验证 Home Assistant 中的恢复副本。",
			reclaimExpired: "清理请求已过期。",
			reclaimReadOnly: "面板存储处于只读状态。",
			reclaimTransferFailed: "无法将本地备份复制到 Home Assistant。",
			recoveryFiles: "手动恢复文件",
			recoveryFilesHelp: "下载 SQLite 文件以手动恢复。",
			backupPinned: "清理面板备份时仍需要此备份。",
			intro: "Panel Assistant 每天、在设置发生变化时以及每次更新应用前，都会备份各面板的设置。你可以用备份将面板恢复到之前的状态，也可以用旧面板的备份设置新面板。",
			loading: "正在读取备份…",
			loadFailed: "无法读取备份。",
			noPanels: "尚未添加任何面板。",
			removed: "已移除",
			removedPanelName: "{panel}（已移除）",
			lastBackup: "最近的备份：{time} · {reason}",
			noBackups: "暂无备份",
			automaticBackupsUnavailable: "自动备份要求面板应用已连接，并且支持无需批准的备份。选择“立即备份”后，可能需要在面板上批准。",
			whenBackedUp: "首次备份将在下一次每日检查时创建。也可以选择“立即备份”来创建。",
			checkStored: "上次检查：{time} · 设置有变化，已保留备份。",
			checkUnchanged: "上次检查：{time} · 设置没有变化。",
			checkFailed: "上次检查：{time} · 无法备份面板。",
			notChecked: "尚未检查",
			spaceUsed: "此面板的备份占用 {size}。",
			removedNote: "此面板已于 {removed} 从 Home Assistant 移除。它的备份将于 {due} 删除，在此之前可以用其中任意一份备份来恢复新面板。",
			triggerScheduled: "每日备份",
			triggerChange: "设置已更改",
			triggerBeforeUpdate: "应用更新前",
			triggerBeforeRestore: "恢复前",
			triggerManual: "手动备份",
			backupsOne: "保留了 1 份备份",
			backupsMany: "保留了 {count} 份备份",
			appBuild: "应用构建版本 {build}",
			backUpNow: "立即备份",
			backingUp: "正在备份…",
			backedUp: "已完成备份。",
			backUpFailed: "无法备份面板。面板需要连接到 Home Assistant。",
			download: "下载",
			downloadFailed: "无法下载备份。",
			restore: "恢复…",
			delete: "删除",
			deleteConfirm: "要删除 {time} 的备份吗？此操作无法撤销。",
			deleted: "备份已删除。",
			deleteFailed: "无法删除备份。",
			notKept: "该备份已不再保留。",
			fromAnother: "从其他面板的备份恢复",
			fromAnotherHelp: "如果此面板用于替换另一台面板，可以使用旧面板的备份进行设置。",
			chooseBackup: "选择备份",
			restoreTitle: "要将 {panel} 恢复到 {time} 的备份状态吗？",
			restoreTitleOther: "要用 {source} 在 {time} 的备份恢复 {panel} 吗？",
			previewing: "正在向 {panel} 查询此备份会带来哪些更改…",
			previewNoSummary: "面板未提供更改摘要。",
			previewSettings: "将恢复的设置数：{count}",
			previewProfiles: "将恢复的面板配置方案数：{count}",
			previewWakeWords: "将恢复的唤醒词数：{count}",
			previewCompanion: "Home Assistant Companion 应用的登录状态将恢复。",
			previewSkipped: "以下内容不适用于此面板，将被跳过：{items}",
			previewRestart: "面板将重启以完成恢复。",
			previewStateUnavailable: "无法从此备份读取部分已保存的状态。这部分状态将保持原样。",
			restoreSafety: "恢复前，Panel Assistant 会先备份 {panel} 的当前状态，以便撤销此次恢复。",
			restoreNow: "立即恢复",
			cancel: "取消",
			close: "关闭",
			restoring: "正在备份 {panel}，随后将进行恢复…",
			restoreStarted: "{panel} 正在恢复备份。",
			restoreNotBackedUp: "无法先备份面板，因此未恢复任何内容。",
			restoreRefused: "面板未能恢复备份：{reason}",
			restoreFailed: "无法启动恢复。未进行任何更改。",
			notConnected: "面板需要连接到 Panel Assistant 才能恢复。未进行任何更改。",
			panelBusy: "面板正在执行其他操作，例如更新。未进行任何更改。请在该操作完成后重试。",
			previewFailed: "面板无法预览此备份，因此未进行任何更改。面板需要连接到 Home Assistant。"
		},
		overview: {
			empty: "尚未有面板关联到 Home Assistant。",
			summaryPanels: "{count} 个面板",
			summaryPanelsOne: "{count} 个面板",
			summaryOnline: "{count} 个在线",
			summaryAttention: "{count} 个需要处理",
			summaryAttentionOne: "{count} 个需要处理",
			summaryRestarting: "{count} 个正在重启",
			summaryOffline: "{count} 个离线",
			statusOnline: "在线",
			statusConnected: "已连接",
			statusAttention: "需要处理",
			statusOffline: "离线",
			statusNotLoaded: "未加载",
			statusRestarting: "正在重启",
			status_another_home_assistant: "已登录另一个 Home Assistant",
			status_cannot_reach_home_assistant: "无法连接 Home Assistant",
			status_certificate_untrusted: "面板不信任 Home Assistant 的证书",
			status_not_signed_in: "未登录 Home Assistant",
			restart_update: "正在更新 · 约一分钟后恢复",
			restart_settings: "正在应用设置 · 稍后恢复",
			restart_recovery: "正在恢复 · 稍后可用",
			restart_reboot: "系统正在重启 · 约一分钟后恢复",
			repairOpen: "此面板有一项待处理的修复",
			moreRepairs: "{text}（另有 {count} 项）",
			fix: "修复",
			app: "应用",
			update: "可更新至 {version}",
			updateOpen: "打开此更新以进行安装。",
			address: "地址",
			up: "运行时长",
			lastSeen: "上次通信",
			ago: "{time}前",
			cpu: "CPU",
			memory: "内存",
			soc: "SoC",
			wifi: "Wi-Fi",
			screen: "屏幕",
			brightness: "亮度",
			off: "关闭",
			dashboard: "仪表盘",
			dashboardTitle: "显示仪表盘。如果已显示，则重新加载",
			identify: "识别",
			identifying: "正在识别…",
			view: "查看并控制",
			viewOnly: "查看",
			reboot: "重启",
			rebootNow: "立即重启",
			cancel: "取消",
			failed: "无法连接 {panel}。未进行任何更改。",
			whyOffline: "面板重新连接后即可恢复控制。",
			whyRestarting: "面板恢复运行后即可恢复控制。",
			whyNoSession: "面板连接到 Panel Assistant 后即可恢复控制。",
			refresh: "↻ 刷新",
			close: "关闭",
			back: "← 返回",
			launcher: "Android 主屏幕",
			androidSettings: "Android 设置",
			capturing: "正在截取屏幕…",
			tapHint: "点击图片即可点按面板屏幕上的对应位置。",
			viewOnlyHint: "此面板支持查看屏幕，但不接受远程点按。",
			shotFailed: "面板未发送截图。请尝试“刷新”。",
			sendingTap: "正在发送点按操作…",
			tapDone: "已发送点按操作。截图已更新。",
			tapUnknown: "点按结果未知，正在截取屏幕…",
			tapUnknownDone: "点按结果未知。这是面板当前的屏幕画面。",
			sending: "正在发送…",
			sentShort: "已发送。",
			sent: "已发送，正在截取屏幕…",
			sentDone: "已发送。截图已更新。",
			commandFailed: "面板未执行该命令。未进行任何更改。"
		}
	}
}), r = n.en, i = Object.keys(n);
function a(e) {
	if (typeof e != "string") return "en";
	let t = e.trim().replaceAll("_", "-").toLowerCase();
	if (t === "pt-br" || t.startsWith("pt-br-")) return "pt-BR";
	if (t === "zh" || t === "zh-cn" || t.startsWith("zh-cn-") || t === "zh-sg" || t.startsWith("zh-sg-") || t === "zh-hans" || t.startsWith("zh-hans-")) return "zh-Hans";
	let n = t.split("-")[0];
	return i.includes(n) ? n : "en";
}
function o(e, t, i = n) {
	let o = r[e], s = i[a(t)]?.[e], c = (e) => [...e.matchAll(/\{([A-Za-z_]+)\}/g)].map((e) => e[1]).sort().join(",");
	return Object.fromEntries(Object.entries(o).map(([e, t]) => {
		let n = s?.[e];
		return [e, typeof n == "string" && (n || !t) && c(n) === c(t) ? n : t];
	}));
}
function s(e, t) {
	return e.replace(/\{([A-Za-z_]+)\}/g, (e, n) => Object.hasOwn(t, n) ? String(t[n]) : e);
}
Object.freeze({
	repository: "panel-assistant/android",
	commit: "5a6f22c48d3aea5bfd9fdce361e712cf4023cf51",
	sha256: {
		TOKENS_CSS: "d5414aa1d2f10251f1b8ecb93928cf7753918e693e9168a7fc45ae27f4c00395",
		COMPONENTS_CSS: "dd55b2ccda7798c604f6c4f9f5c78466bbfcf45e296343d5b030afbd4fda452e",
		ICON_SVG: "7c67447903573a39586503128cf5cab60989f86ba3fdaa45070a1211990278d7",
		NAME_SVG: "62d6cba58c86fd2fe160822da9e8eeb09e1a2157738e63ffb2305c5a87208568"
	}
});
var c = "/* Generated from tools/tokens/tokens.json by tools/tokens/tokens.py; do not edit.\n   Dark is the default. The light values apply when the viewing browser prefers light, unless\n   ?theme=dark pinned dark (`data-theme` on the document, `theme` on a Panel Assistant host), and\n   whenever ?theme=light pinned light. `:host` serves a shadow root, `:root` a page. */\n:root,:host{color-scheme:dark;\n  --bg:#111;--card:#181818;--card-head:#222;--input-bg:#1c1c1c;--input-bg2:#161616;--card-border:#242424;\n  --divider:#2a2a2a;--config-divider:#3a3a3a;--border:#333;--border2:#383838;--border-strong:#444;--text:#eee;\n  --text-bright:#fff;--text-soft:#ccc;--tab:#bbb;--dim:#888;--accent:#9af;--accent2:#9cf;--ok-dim:#8a8;\n  --icon:#7c8a99;--icon-dim:#6a7a8a;--hover:#1a1a1a;--knob:#eee;--disabled-bg:#222;--disabled-fg:#666;\n  --shadow:#000;--shimA:#141414;--shimB:#1f1f1f;--plot:#0d0d0d;--vtagrec-bg:#1f4d2e;--vtagrec-fg:#8fe0a8;\n  --setup-bg:#3a2f10;--setup-fg:#f5c451;--setup-link:#ffd97a;--crit-bg:#3a1512;--crit-fg:#ffb3a6;\n  --profile-danger-fg:#ffb3a6;--crit-link:#ffc9bf;--info-bg:#12233a;--info-bd:#2a557a;--info-fg:#9cc4ee;\n  --info-link:#bcd9f5;--api-desc:#667;--api-error:#d9534f;--api-ok:#5ad18a;\n  --autobright-band:rgba(74,158,255,.15);--autobright-grid:#343a44;--autobright-label:#888;\n  --backup-plain-warn:#c88;--cap-degraded:#d9a528;--cap-none:#d04a3b;--cap-ok:#48c774;--cfglink:#4a6a8a;\n  --chart-bg:#0d0d0d;--chart-blocked:#f5a623;--chart-cpu:#4a9eff;--chart-expected:#f1bd52;--chart-gpu:#f5a623;\n  --chart-grid:#383838;--chart-interaction:#d04a3b;--chart-label:#888;--chart-observed:#4a9eff;\n  --chart-proposed:#b77cff;--chart-ram:#48c774;--chart-updates:#4a9eff;--edge-crit:#e05a48;\n  --edge-info:#3d7fd0;--fact-warn:#f5c451;--fg-bad:#d04a3b;--fg-faint:#666;--fg-muted:#888;--fg-ok:#48c774;\n  --fg-warn:#d9a528;--highlight:#4a9eff;--install-rule:#2a2a2a;--link:#9cf;--listbox-shadow:rgba(0,0,0,.28);\n  --log-error:#f07868;--log-info:#cfcfcf;--log-verbose:#777;--log-warn:#f5c451;--primary-text:#fff;\n  --pkg-active:#3fb950;--pkg-dialog-bg:#1a1a1a;--pkg-dialog-border:#333;--pkg-dialog-fg:#eee;\n  --pkg-divider:#222;--pkg-note:#9aa;--pkg-protected:#777;--primary:#2557a7;--profile-danger-border:#8b342f;\n  --profile-editor-active-line:rgba(127,153,204,.09);--profile-editor-selection:rgba(77,121,195,.35);\n  --profile-issue-error:#d05248;--profile-issue-info:#4284bb;--profile-issue-warning:#c6952d;\n  --profile-modal-backdrop:rgba(0,0,0,.66);--profile-modal-shadow:rgba(0,0,0,.5);--profile-ok-fg:#9ee5ad;\n  --pswitch-border:#2a3550;--pswitch-border-hover:#4a6ba0;--screenshot-backdrop:rgba(0,0,0,.72);\n  --screenshot-error:#e07868;--screenshot-frame-bg:#000;--self-row-border:#2a2a2a;--shot-failed-fg:#a88;\n  --sleep-allow:#9aafc2;--sleep-allow-fg:#172533;--sleep-blocked-a:#a33b3b;--sleep-blocked-b:#5b2626;\n  --sleep-detected:#c89a18;--sleep-detected-fg:#17130a;--sleep-hold:#287dcc;--sleep-inhibited-stripe:#f1bd52;\n  --sleep-interval-fg:#fff;--sleep-loading-overlay:rgba(18,22,28,.76);--sleep-off:#68727f;\n  --sleep-off-fg:#f4f6f8;--sleep-policy-lane:rgba(74,158,255,.11);--status-bad:#d34b42;--status-ok:#45a65a;\n  --status-warn:#c58a16;--uninstall-select-bg:#1c1c1c;--uninstall-select-border:#444;\n  --uninstall-select-fg:#eee;--api-response-fg:#cdd;}\n@media (prefers-color-scheme: light){:root:not([data-theme=dark]),:host(:not([theme=dark])){color-scheme:light;\n  --bg:#f2f3f5;--card:#fff;--card-head:#e7ebef;--input-bg:#f6f7f9;--input-bg2:#fafbfc;--card-border:#d9dde3;\n  --divider:#e4e7ec;--config-divider:#e4e7ec;--border:#c9cfd7;--border2:#c4cad2;--border-strong:#b6bec8;\n  --text:#1b2430;--text-bright:#000;--text-soft:#2c3644;--tab:#4a5462;--dim:#6a7480;--accent:#1e56a8;\n  --accent2:#0b6a8e;--ok-dim:#3f7d49;--icon:#5b6b7a;--icon-dim:#74818f;--hover:#e9ecef;--knob:#fff;\n  --disabled-bg:#e2e5e9;--disabled-fg:#9aa3ad;--shadow:rgba(0,0,0,.18);--shimA:#e8eaee;--shimB:#f6f7f9;\n  --plot:#e8ecf0;--vtagrec-bg:#d9efe0;--vtagrec-fg:#1f6b3a;--setup-bg:#fcf4dc;--setup-fg:#7a5a10;\n  --setup-link:#8a6400;--crit-bg:#fceceb;--crit-fg:#a02c20;--profile-danger-fg:#a02c20;--crit-link:#7c1f16;\n  --info-bg:#e9f1fb;--info-bd:#b9d2ec;--info-fg:#26567e;--info-link:#1a4468;}}\n:root[data-theme=light],:host([theme=light]){color-scheme:light;\n  --bg:#f2f3f5;--card:#fff;--card-head:#e7ebef;--input-bg:#f6f7f9;--input-bg2:#fafbfc;--card-border:#d9dde3;\n  --divider:#e4e7ec;--config-divider:#e4e7ec;--border:#c9cfd7;--border2:#c4cad2;--border-strong:#b6bec8;\n  --text:#1b2430;--text-bright:#000;--text-soft:#2c3644;--tab:#4a5462;--dim:#6a7480;--accent:#1e56a8;\n  --accent2:#0b6a8e;--ok-dim:#3f7d49;--icon:#5b6b7a;--icon-dim:#74818f;--hover:#e9ecef;--knob:#fff;\n  --disabled-bg:#e2e5e9;--disabled-fg:#9aa3ad;--shadow:rgba(0,0,0,.18);--shimA:#e8eaee;--shimB:#f6f7f9;\n  --plot:#e8ecf0;--vtagrec-bg:#d9efe0;--vtagrec-fg:#1f6b3a;--setup-bg:#fcf4dc;--setup-fg:#7a5a10;\n  --setup-link:#8a6400;--crit-bg:#fceceb;--crit-fg:#a02c20;--profile-danger-fg:#a02c20;--crit-link:#7c1f16;\n  --info-bg:#e9f1fb;--info-bd:#b9d2ec;--info-fg:#26567e;--info-link:#1a4468;}\n", l = ".topbar{position:sticky;top:0;z-index:20;background:var(--bg);box-shadow:0 6px 14px -10px var(--shadow);margin-bottom:16px}\n.topbar .nav{margin-bottom:0;padding-bottom:2px}\n/* Page header lock-up from the brand asset set (website src/brand): beside a mark H high the name is drawn\n   0.536 H tall (Sora 40 beside a 56 mark; name.svg is its 30-unit ink box), 0.18 H away, with its baseline\n   on the bottom edge of the house, 0.233 H above the mark's foot. The version caption fills that 0.233 H\n   under the name, so the header keeps the old logo's height (H = 2.1 x 1.3rem) and its first-paint size. */\n.logo{height:2.73rem;width:3.64rem;margin-right:.49rem;flex:none}\n.brand{display:flex;flex-direction:column;align-self:flex-end;flex:none;white-space:nowrap;color:var(--text)}\n.brand-name{display:block;height:1.4625rem;width:14.084rem;fill:currentColor}\n.brand-version{display:block;height:.636rem;font-size:11px;line-height:.636rem;color:var(--dim);font-weight:400}\n.cards{columns:400px;column-gap:18px;container:panelcards/inline-size}\n.card{background:var(--card);border:1px solid var(--card-border);border-radius:12px;padding:14px 16px;margin:0 0 18px;break-inside:avoid;-webkit-column-break-inside:avoid;box-sizing:border-box;--single-column:0}\n/* A list of setting rows laid out as a card wall: each row stays whole in its column. */\n.cards>.frow{break-inside:avoid;-webkit-column-break-inside:avoid}\n/* Card title-bar: a subtly demarcated full-width header (slight tint + divider) separating the title\n   from content. Also the intended drag handle for card reordering + home for a collapse triangle. */\n.card h2{margin:-14px -16px 12px;padding:9px 16px;background:var(--card-head);border-bottom:1px solid var(--divider);border-radius:12px 12px 0 0;font-size:.95rem;color:var(--accent2);text-transform:uppercase;letter-spacing:.04em}\n@container panelcards (width < 818px){.card{content-visibility:auto;contain-intrinsic-size:auto 300px;--single-column:1}}\n.note{color:var(--ok-dim);margin-top:8px;font-size:.82rem;overflow-wrap:break-word}   /* a long code sample or package id breaks rather than scrolling the page */\n/* Self-contained so it looks identical on <button> AND <a> (the \"Open in HA\" link) — anchors don't\n   inherit the button{} border/radius/colour, so spell them out + kill the link underline. */\n.pbtn{font-size:.8rem;padding:6px 12px;background:var(--input-bg);border:1px solid var(--border-strong);border-radius:8px;color:var(--text);cursor:pointer;text-decoration:none;display:inline-block;line-height:1.3;font-family:inherit}\n/* Button: bare <button> and .pbtn.primary are the primary action, .pbtn the quiet one; .on is a pressed quiet button. */\n.pbtn.primary,.pbtn.on{background:var(--primary);border-color:var(--primary);color:var(--primary-text)}\n.pbtn.danger{border-color:var(--profile-danger-border);color:var(--profile-danger-fg)}   /* a quiet button whose action cannot be taken back */\n.pbtn:disabled{opacity:.4;cursor:not-allowed}   /* capability missing (no a11y / no root) — shown but inert */\n/* Notice row: every advisory on these pages, one line the height of the old strip. Severity is the pill\n   word (Notice.kt / HaNotice in i18n.js), never a fill: the five that ask for attention carry one accent\n   dot, Unavailable and Resolved an outlined pill with none. Narrow widths wrap the action under the text. */\n.notice{display:flex;flex-wrap:wrap;gap:6px 14px;align-items:center;background:var(--card);border:1px solid var(--border);border-radius:8px;padding:12px 14px;margin:10px 0!important;color:var(--text);font-size:.92rem;overflow-wrap:anywhere}\n/* Pill: one word in an outlined capsule, the one badge on every page. A pill that asks for attention\n   carries the accent dot (.pill.dot; a notice row's pill unless it is Unavailable or Resolved); state is\n   the word, never a fill colour. */\n.pill,.notice-pill{display:inline-flex;align-items:center;gap:6px;flex:0 0 auto;white-space:nowrap;padding:0 10px;line-height:1.3;border-radius:999px;border:1px solid var(--border-strong);font-size:.82rem;font-weight:600;vertical-align:middle}\n.pill.dot::before,.notice-pill::before{content:\"\";width:7px;height:7px;border-radius:50%;background:var(--accent)}\n.card h2 .pill{float:right;color:var(--text)}   /* the title bar is accent-coloured; elsewhere a pill takes its context's colour */\n.notice[data-severity=unavailable] .notice-pill::before,.notice[data-severity=resolved] .notice-pill::before{display:none}\n.notice[data-severity=unavailable],.notice[data-severity=resolved]{color:var(--dim)}\n.notice-text{flex:1 1 18rem;min-width:0}\n.notice-title{font-weight:600}\n.notice-detail{color:var(--dim)}\n.notice a{color:var(--accent);font-weight:600}\n.notice-action{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-left:auto}\n.nav{display:flex;gap:2px;flex-wrap:wrap;margin:0 0 16px;border-bottom:1px solid var(--card-border)}\n.nav a{padding:9px 16px;color:var(--tab);text-decoration:none;border-bottom:2px solid transparent;font-size:.95rem}\n.nav a:hover{color:var(--text);background:var(--hover)}\n.nav a.active{color:var(--text-bright);border-bottom-color:var(--primary)}\n.nav .disabled-tab{padding:9px 16px;color:var(--dim);opacity:.45;border-bottom:2px solid transparent;cursor:not-allowed}\n.entity-bulk{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:10px}\n.entity-pager{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:10px}\n.tablewrap{overflow:hidden;max-width:100%;container:entitytable/inline-size}.entity-table{width:100%;table-layout:fixed;border-collapse:collapse;font-size:.85rem}.entity-table th,.entity-table td{padding:8px 10px;border-bottom:1px solid var(--card-border);text-align:left;vertical-align:middle;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.entity-table .col-select{width:34px;padding-left:6px;padding-right:4px}.entity-table .col-entity{width:auto}.entity-table .col-access{width:190px;text-align:center}.entity-table .col-rate{width:185px;text-align:center}.entity-table .col-reason{width:145px}.entity-table .col-last{width:95px}.entity-table .col-override{width:115px}.entity-table code{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;line-height:1.35}.entity-table select{width:auto;max-width:100%}.metric-rank{font-family:inherit;font-variant-numeric:tabular-nums}.rank-low{color:var(--status-ok)}.rank-mid{color:var(--status-warn)}.rank-high{color:var(--status-bad)}.reason-icons{display:none}.reason-icon{display:inline-flex;align-items:center;justify-content:center;width:20px;height:20px;margin-right:3px;border:1px solid var(--border);border-radius:50%;font-size:.76rem;color:var(--dim)}\n@container entitytable (width <= 1126px){.entity-table .col-last{display:none}.entity-table .col-entity{width:auto}}\n@container entitytable (width <= 876px){.entity-table .col-access{display:none}}\n@container entitytable (width <= 710px){.entity-table .col-rate{display:none}}\n@container entitytable (width <= 550px){.entity-table .col-reason{width:82px}.entity-table .reason-text{display:none}.entity-table .reason-icons{display:inline-flex}.entity-table .col-override{width:104px}.entity-table th,.entity-table td{padding-left:6px;padding-right:6px}}\n.entity-table th button{appearance:none;display:inline-block;border:0;background:transparent;color:inherit;font:inherit;font-weight:700;padding:0;cursor:pointer}.entity-table th button:hover,.entity-table th button.sorted{color:var(--accent2)}.entity-table th button.sorted::after{content:attr(data-dir);font-size:0}.entity-table th button[data-dir=\"asc\"]::after{content:\" \\2191\";font-size:inherit}.entity-table th button[data-dir=\"desc\"]::after{content:\" \\2193\";font-size:inherit}\n/* Sortable headers are buttons, which an ellipsis cannot shorten: the header row may grow instead, each\n   button stays on one line, its period hint sits on its own line, and the metric columns are wide enough\n   for the longest shipped label so no header is clipped or slides under its neighbour. */\n.entity-table th{white-space:normal;vertical-align:bottom}\n.entity-table th button{white-space:nowrap;text-align:inherit;max-width:100%}\n.entity-table th small{display:block;font-weight:400;white-space:normal}\n.entity-table .col-rate{width:215px}\n.entity-table .col-last{width:135px}\n.entity-table .col-override{width:140px}\n@container entitytable (width <= 550px){.entity-table .col-reason{width:72px}.entity-table .col-override{width:132px}\n  /* The entity id is the row's identity: wrap it rather than cut it to a few characters. */\n  .entity-table td.col-entity,.entity-table td.col-entity code{white-space:normal;overflow-wrap:anywhere}}\n/* The entity table's sortable headers are single words that cannot wrap: smaller header type lets the\n   Override column fit its longest translation while the entity column keeps its own header whole. The\n   width is in rem so it grows with the header text under a larger browser text size. */\n@container entitytable (width <= 429px){.entity-table th{font-size:.72rem}.entity-table .col-override{width:7.75rem}}\n/* On a phone-width table three columns leave the entity a few characters a line. Each entity takes two\n   lines instead: its tick and its name and id at full width, then why it is listed beside its menu. The heading row\n   takes the same two lines, so every sort control stays where its column is. */\n@container entitytable (width <= 429px){\n  .entity-table,.entity-table thead,.entity-table tbody{display:block}\n  .entity-table tr{display:grid;grid-template-columns:auto minmax(0,1fr) auto;align-items:center;border-bottom:1px solid var(--card-border)}\n  .entity-table tr>th,.entity-table tr>td{display:block;width:auto;border-bottom:0}\n  .entity-table tr>.col-select{grid-column:1;grid-row:1 / 3}\n  .entity-table tr>.col-entity{grid-column:2 / 4;grid-row:1;padding-bottom:0}\n  .entity-table tr>.col-reason{grid-column:2;grid-row:2;width:auto;padding-top:0;padding-bottom:6px;white-space:normal}\n  .entity-table tr>.col-override{grid-column:3;grid-row:2;padding-top:0;padding-bottom:6px;width:7.75rem}\n  .entity-table tr>th.col-select{grid-row:1}\n  .entity-table .reason-text{display:inline}.entity-table .reason-icons{display:none}\n}\n.navburger{display:none;flex:none;align-self:center;font-size:1rem;line-height:1}\n.nav-collapsed .navburger{display:inline-flex;align-items:center}\n.nav-collapsed .nav{display:none}                  /* collapsed + closed: just the hamburger */\n/* Open menu: an OVERLAY dropdown (absolute, anchored below the header inside the sticky .topbar) so it\n   floats over the page instead of pushing content down. */\n.nav-collapsed.nav-open .nav{display:flex;flex-direction:column;flex-wrap:nowrap;gap:0;\n  position:absolute;top:100%;left:0;z-index:30;min-width:180px;\n  background:var(--input-bg);border:1px solid var(--divider);border-radius:0 0 10px 10px;box-shadow:0 10px 22px -6px var(--shadow);overflow:hidden}\n.nav-collapsed.nav-open .nav a{width:100%;box-sizing:border-box;border-bottom:1px solid var(--card-border);border-left:3px solid transparent}\n.nav-collapsed.nav-open .nav a:last-child{border-bottom:0}\n.nav-collapsed.nav-open .nav a.active{border-left-color:var(--primary);background:var(--card)}\n.nav.nav-measure{flex-wrap:nowrap;overflow:hidden}     /* measurement only — force one line so overflow is detectable */\n/* A label's last word, the advanced diamond and the help button never wrap apart. */\n.flabel-tail{white-space:nowrap}\n.adv-mark{display:inline-block;margin-left:.3rem;font-size:.55em;line-height:1;color:var(--dim);vertical-align:middle}\n.info-btn{display:inline-flex;align-items:center;justify-content:center;width:18px;height:18px;margin-left:.4rem;padding:0;vertical-align:middle;position:relative;top:-.1em;border-radius:50%;border:1px solid var(--border-strong);background:transparent;color:var(--accent2);font:italic 700 .72rem/1 Georgia,serif;cursor:pointer}\n.info-btn::before{content:\"i\"}\n.info-btn:hover,.info-btn[aria-expanded=true]{background:var(--info-bg);border-color:var(--info-bd)}\n/* One help popover per page, in the top layer where supported, fixed otherwise. It scrolls within\n   itself and never hands a scroll on to the page. */\n.cfg-help{display:none;position:fixed;inset:auto;margin:0;z-index:40;box-sizing:border-box;width:min(360px,calc(100vw - 32px));max-height:min(60vh,420px);overflow:auto;overscroll-behavior:contain;background:var(--card);color:var(--text);border:1px solid var(--border-strong);border-radius:10px;box-shadow:0 18px 55px var(--shadow);padding:12px 14px}\n.cfg-help.open{display:block}\n.cfg-help::backdrop{background:transparent}\n.cfg-help-head{display:flex;align-items:flex-start;gap:8px;margin-bottom:6px}\n.cfg-help-head b{flex:1;min-width:0;font-size:.9rem;color:var(--accent)}\n.cfg-help-close{flex:0 0 auto;width:26px;height:26px;line-height:1;padding:0;display:inline-flex;align-items:center;justify-content:center;background:none;border:1px solid var(--border);border-radius:6px;color:var(--dim);cursor:pointer;font-size:1rem}\n.cfg-help-body{font-size:.84rem;line-height:1.45;overflow-wrap:anywhere}\n.cfg-help-body p{margin:0 0 8px}.cfg-help-body p:last-child{margin-bottom:0}\n.cfg-help-body ul{margin:0 0 8px;padding-left:18px}.cfg-help-body li{margin:2px 0}\n.cfg-help-body a,.cfg-help-foot a{color:var(--accent2)}\n.cfg-help-body code{font-size:.92em}\n.cfg-help-foot{margin-top:8px;padding-top:8px;border-top:1px solid var(--divider);font-size:.76rem}\n@media (max-width:600px){.cfg-help{left:16px;right:16px;top:auto;bottom:calc(16px + env(safe-area-inset-bottom,0px));width:auto;max-height:55vh}}\n/* A label's first line shares the text baseline of the control beside it. A switch or an icon button has no\n   text, so each carries a zero-width strut that puts its baseline where centred text would sit. */\n.frow{display:flex;align-items:baseline;gap:12px;padding:10px 0;border-top:1px solid var(--config-divider)}\n.toggle,.pip{display:inline-flex;align-items:center}\n.toggle::before,.pip::before{content:\"\";flex:none;width:0;height:.68rem}\n/* Labels start level with the top of their control rather than centring on a tall one. */\n.frow .flabel>span:first-child{display:block;min-height:24px;line-height:24px}\n.card>h2+.frow{border-top:0}\n/* The label keeps room for its last word and help button; a control that no longer fits beside it\n   wraps below instead of covering the button. */\n.frow{flex-wrap:wrap}\n.frow .flabel{flex:1;min-width:min-content;max-width:100%}\n.frow .fctl{margin-left:auto}\n.frow .flabel small,.frow>small{display:block;color:var(--dim);font-weight:400;font-size:.8em;margin-top:2px;overflow-wrap:anywhere}\n.frow>small{flex:1 1 100%;order:1;margin-top:-8px}\n.frow p.flabel,.frow .flabel p{margin:0}\n.frow .fctl{flex:0 0 auto;display:flex;align-items:center;gap:12px;max-width:50%}\n/* A text field keeps its 170px beside its HA-exposure button even where half the row is less (a 400px card\n   at 1280px): the label yields the width, or the control moves under it, instead of the field running\n   past the card. A flex item's automatic minimum is capped by its max-width; an explicit one is not. A\n   menu is left to shrink: its widest choice can be far wider than the row. */\n.frow .fctl:has(>input[type=text],>input[type=password],>input[type=number],>input[type=search],>.ha-entity-picker){min-width:min-content}\n/* An action row keeps its button on one line: when a translation no longer fits beside the label, the\n   button moves below it intact instead of wrapping inside itself. The label starts at its title's width,\n   so a title and its button share the line whenever they fit and the button wraps only when they do not;\n   the lines under the title take the width the title leaves and do not size the label. (A fixed 10em start\n   wrapped a short title's button in four languages at 1280 px; no start at all let a Chinese label shrink to\n   one character beside a file picker.) */\n.frow.frow-action{flex-wrap:wrap}\n.frow.frow-action .flabel{flex:1 1 auto}\n.frow.frow-action .flabel>:not(:first-child){contain:inline-size}\n.frow.frow-action .fctl{max-width:100%;margin-left:auto;flex-wrap:wrap}\n/* A button in any row keeps its text on one line; the control beside it yields the width instead. */\n.frow .fctl>.pbtn{white-space:nowrap;flex-shrink:0}\n.frow.dependency-disabled{opacity:.48}\n/* Keep native dropdowns aligned with the text fields beside them.  WebView's native select\n   metrics are otherwise shorter than equivalent inputs even when padding and font match. */\n.frow input[type=text],.frow input[type=password],.frow input[type=number],.frow input[type=search],.frow select{box-sizing:border-box;height:34px;background:var(--input-bg2);border:1px solid var(--border2);color:var(--text);border-radius:6px;padding:6px 8px;min-width:170px;font:inherit}\n/* A linked setting adds its HA-exposure button beside the control. Let a direct native select yield\n   its 170px preferred width inside the 50% control column instead of spilling the exact button+gap\n   excess beyond a 400px masonry card. Wrapped pickers retain their narrower dedicated rules below. */\n.frow .fctl>select{min-width:0;max-width:100%}\n/* WebKit keeps a select's vertical padding inside the fixed 34px box and clips the value text; the\n   browser centres select text itself, so only the horizontal padding is needed. */\n.frow select{padding-top:0;padding-bottom:0}\n/* A field row on a wide page: the menu or field follows its label directly and takes the spare width, up to\n   a reading width; a button stays after it. It wraps under the label when the row is too narrow. */\n.frow.frow-field .flabel{flex:0 0 auto}\n.frow.frow-field .fctl{flex:1 1 0;min-width:min(12em,100%);max-width:40rem;margin-left:0}\n.frow.frow-field .fctl{flex-wrap:wrap}\n/* A menu is as wide as its longest choice and a text field has one set width; neither stretches to the card. */\n.frow.frow-field .fctl>select{flex:0 1 auto;min-width:min(8rem,100%)}.frow.frow-field .fctl>input{flex:0 1 20rem;min-width:0}\n.toggle{position:relative;box-sizing:content-box;width:40px;height:22px;border-radius:12px;background:var(--border);border:1px solid var(--border-strong);cursor:pointer;transition:.15s;flex:0 0 auto}\n.toggle.on,input:checked+.toggle{background:var(--primary);border-color:var(--primary)}\n.toggle.blocked{opacity:.4;cursor:not-allowed}\n.toggle::after{content:\"\";position:absolute;top:2px;left:2px;width:18px;height:18px;border-radius:50%;background:var(--knob);transition:.15s}\n.toggle.on::after,input:checked+.toggle::after{left:20px}\n.toggle:focus-visible,input:focus-visible+.toggle,.pip:focus-visible{outline:2px solid var(--accent);outline-offset:3px}\n.muted{color:var(--dim)}\n\n/* On a phone a row keeps its control beside the label whenever the two fit, as on a wide page: the rules above\n   wrap the control under the label only when they do not. A menu, number or button keeps its natural width,\n   up to the whole row; a number field is as wide as a few digits, not a text field's 170px. A free-text field\n   (a name, an address, a token) takes the whole row under its label, since its content has no natural width\n   and a label squeezed beside it reads worse than the two stacked. A switch row never wraps. */\n@media(max-width:600px){\n  .frow{gap:8px}\n  .frow .fctl{max-width:100%}\n  .frow .fctl:has(>input[type=text],>input[type=password],>input[type=search],>.ha-entity-picker,textarea){flex:1 1 100%}\n  .frow .fctl>input:is([type=text],[type=password],[type=search]){flex:1 1 auto;min-width:0}\n  .frow .fctl>input[type=number]{min-width:0;width:6em}\n  .frow.frow-compact .flabel{flex:1 1 0;min-width:0}\n}\n.log-toolbar{display:flex;align-items:center;flex-wrap:wrap;gap:8px;margin:0 0 10px}\n.log-source,.log-actions{display:flex;align-items:center;gap:8px;flex:0 0 auto}\n.log-source{font-size:.8rem}\n.log-toolbar select{font:inherit;font-size:.8rem;padding:6px 8px;border-radius:8px;border:1px solid var(--border-strong);background:var(--input-bg);color:var(--text)}\n.log-toolbar .log-filter{width:auto;min-width:140px;flex:1 1 220px;margin:0;box-sizing:border-box;font-size:.95rem;padding:8px 11px;border-radius:8px;border:1px solid var(--border-strong);background:var(--input-bg);color:var(--text)}\n.log-actions{margin-left:auto}\n.log-toolbar .log-follow{display:flex;flex-direction:row;align-items:center;gap:4px;margin:0;white-space:nowrap}\n.logview{height:60vh;overflow-y:auto;background:var(--chart-bg);border:1px solid var(--divider);border-radius:8px;padding:8px 10px;font:.78rem/1.45 ui-monospace,Menlo,Consolas,monospace;white-space:pre-wrap;word-break:break-all}\n/* On a phone, wrap log lines at spaces before splitting a word. */\n@media(max-width:600px){.logview{word-break:normal;overflow-wrap:anywhere}}\n.lg-line{min-height:1em}\n.lg-V,.lg-D{color:var(--log-verbose)}\n.lg-I{color:var(--log-info)}\n.lg-W{color:var(--log-warn)}\n.lg-E,.lg-F{color:var(--log-error)}\n/* Guided setup (/setup) — one linear column, deliberately NOT the .cards masonry: a journey has an\n   order, and multi-column layout destroys it. Reuses the theme tokens and the .notice row so\n   the wizard inherits dark/light for free. */\n.wiz{max-width:520px;margin:0 auto;padding:4px 0 24px}\n.wiz-step .card{margin:0 0 14px}\n.wiz-step h2{text-transform:none;letter-spacing:0;font-size:1.15rem;color:var(--text)}\n/* The step heading is focused programmatically (tabindex=-1) so screen readers announce each new\n   step, but it is not keyboard-reachable, so its default focus ring is pure visual noise — it made the\n   title bar look like a selected text field on load. Suppress the ring; the announcement remains. */\n.wiz-step h2:focus{outline:none}\n.wiz-lead{color:var(--dim);margin:2px 0 14px}\n/* Wizard selects match the form's field metrics — browser-default select text read as tiny against the\n   1rem inputs on hardware review; proportionate, not dominant, not minuscule. */\n.wiz select{width:100%;font:inherit;font-size:1rem;min-height:42px;padding:8px 10px;margin:6px 0;background:var(--input-bg2);border:1px solid var(--border2);color:var(--text);border-radius:6px}\n/* The Custom dashboard-path input sits directly beneath the wizard's select and has to read as the\n   same control family; the generic input metrics are visibly smaller than .wiz select on hardware. */\n.wiz .hd-custom-input{font-size:1rem;min-height:42px;padding:8px 10px;margin:6px 0}\n.wiz .hd-custom-note{display:block;color:var(--dim);line-height:1.45}\n.wiz-fld{display:block;margin:14px 0}\n.wiz-fld>b{display:block;margin-bottom:5px;font-size:.92rem}\n.wiz-fld>small{display:block;color:var(--dim);margin-top:5px;line-height:1.45}\n.wiz-consequence{color:var(--dim);font-size:.88rem;line-height:1.5;margin:10px 0 0;border-left:3px solid var(--divider);padding-left:10px}\n/* Live entity-id preview and wizard banners can contain maximum-length entity IDs or opaque backend\n   values with no break opportunities. Keep those values inside the Setup card without changing the\n   wrapping policy of banners on the other management pages. */\n.wiz-preview,.wiz .notice{overflow-wrap:anywhere;word-break:break-word}\n/* Live entity-id preview: the consequence of the panel-id choice, shown rather than explained. */\n.wiz-preview{margin:8px 0 0;padding:8px 10px;background:var(--input-bg);border:1px solid var(--divider);border-radius:8px;font:.8rem/1.6 ui-monospace,Menlo,Consolas,monospace;color:var(--dim)}\n.wiz-preview b{color:var(--text);font-weight:600}\n/* The one forward affordance on every step: full width, labelled with its consequence. */\n.wiz button.wiz-primary{display:block;width:100%;min-height:46px;font-size:1rem;margin-top:16px}\n/* A pressed save must LOOK pressed: an unstyled disabled state read as \"nothing happened\" on hardware\n   review, and users re-clicked. */\n.wiz .wiz-secondary{display:block;box-sizing:border-box;width:100%;min-height:42px;margin-top:8px;font-size:.95rem}\n.wiz-dots{display:flex;gap:14px;justify-content:center;list-style:none;margin:4px 0 14px;padding:0;flex-wrap:wrap}\n.wiz-dots li{display:flex;align-items:center;gap:6px;font-size:.8rem;color:var(--dim)}\n.wiz-dots li::before{content:\"\";flex:none;width:.55rem;height:.55rem;border-radius:50%;background:var(--dim);opacity:.35}\n.wiz-dots li.done::before{background:var(--ok-dim);opacity:1}\n.wiz-dots li.current{color:var(--text);font-weight:600}\n.wiz-dots li.current::before{background:var(--primary);opacity:1}\n/* Verification is a STATE of a dot, not its own step — users don't experience waiting as a stage. */\n.wiz-dots li.busy::before{background:var(--primary);opacity:1;animation:wiz-breathe 1.6s ease-in-out infinite}\n/* Async status line. The breathing dot is never the only signal — the TEXT changes as time passes, so\n   reduced-motion and screen-reader users get strictly more information than the dot conveys. */\n.wiz-status{display:flex;align-items:baseline;gap:8px;margin:14px 0 0;min-height:1.4em}\n.wiz-status::before{content:\"\";flex:none;width:.55rem;height:.55rem;border-radius:50%;background:var(--primary);animation:wiz-breathe 1.6s ease-in-out infinite;align-self:center}\n.wiz-status.ok::before{background:var(--ok-dim);animation:none}\n@keyframes wiz-breathe{0%,100%{opacity:.35}50%{opacity:1}}\n@media (prefers-reduced-motion:reduce){.wiz-dots li.busy::before,.wiz-status::before{animation:none;opacity:.85}}\n/* The area confirmation that shares the wizard's dashboard page. */\n/* Deterministic bring-up milestones (proof card): real signals, no spinner. */\n.wiz-milestones{margin:12px 0 0;border-left:3px solid var(--divider);padding-left:12px}\n.wiz-milestone{margin:4px 0;color:var(--dim);font-size:.88rem;line-height:1.5;overflow-wrap:anywhere}\n.wiz-milestones progress{display:block;width:100%;max-width:100%;accent-color:var(--primary)}\n.hd-area-label{display:block;margin:16px 0 5px;font-size:.92rem}\n.hd-area-note{display:block;color:var(--dim);margin-top:5px;line-height:1.45}\n/* Sign-in routes: the recommended one first and visually primary, both honest about the account. */\n.wiz-route{border:1px solid var(--divider);border-radius:10px;padding:12px 14px;margin:10px 0}\n.wiz-route.recommended{border-color:var(--primary)}\n.wiz-route .pill{margin-left:6px}\n.wiz-route p{margin:6px 0;color:var(--dim);font-size:.9rem;line-height:1.5}\n.wiz-escape{text-align:center;margin:6px 0 0}\n.wiz-escape a{color:var(--dim)}\n.wiz details{margin:10px 0 0}\n.wiz details summary{cursor:pointer;color:var(--accent)}\n.wiz details p{color:var(--dim);font-size:.9rem;line-height:1.55}\n@media (max-width:600px){.wiz{padding-left:2px;padding-right:2px}.wiz-dots{gap:10px}}\n/* Status text: muted, and the error colour when the controller marks it. */\n.muted[data-kind=error]{color:var(--status-bad)}\n/* The checkbox behind a .toggle switch is kept for state and focus but not drawn. */\n:where(input):has(+.toggle){position:absolute;opacity:0;width:1px;height:1px;margin:0}\n/* A multi-line text field in a row: full row width under its label, field colours, monospace. */\n.frow textarea{box-sizing:border-box;flex:1 1 100%;width:100%;min-height:18em;resize:vertical;padding:6px 8px;background:var(--input-bg2);border:1px solid var(--border2);border-radius:6px;color:var(--text);font:.8rem/1.6 ui-monospace,Menlo,Consolas,monospace;white-space:pre-wrap;overflow-wrap:anywhere;tab-size:2}\n/* A preview block written into a pre keeps its line breaks and wraps; an empty one takes no space. */\npre.wiz-preview{white-space:pre-wrap}\npre.wiz-preview:empty{display:none}\n/* A log line built from parts reads as one text run. */\n.lg-line>span+span::before{content:\" \"}\n/* A row whose menu sits directly in the row (no .fctl) lets a long unbroken label, such as an entity id, wrap. */\n.frow:has(>select) .flabel{min-width:0;overflow-wrap:anywhere}\n/* Phone width (Panel Assistant sidebar on a phone): a card title keeps one line in every locale, so the uppercase\n   tracking goes and the type steps down; its lowercase status suffix drops onto its own line beneath.\n   Long translated action labels keep one line: tighter side padding, never wider than the card. */\n@media (max-width:479px){.card h2{font-size:.8rem;letter-spacing:0}.card h2 small{display:block}\n  .pbtn{font-size:.75rem;padding-left:8px;padding-right:8px;max-width:100%;box-sizing:border-box}}\n/* Inline advisories keep their host's footprint and type size; severity uses the shared pill. */\n.notice.notice-inline{background:transparent;border:0;border-radius:0;padding:0;margin:0!important;\n  gap:6px 9px;font-size:inherit;color:inherit}\n.notice-inline .notice-text{flex:1 1 12rem}\n/* A note kept to a reading measure on a wide page instead of one line across it. */\n.note-measure{max-width:80ch}\n/* Collapsible card: <details class=\"card\"><summary>Title</summary>…</details>. The summary is the card's\n   title bar, drawn as .card h2 is, with a disclosure triangle before the title. Closed, the card is its\n   title bar alone; the bar keeps its height and border width in both states, so opening never moves it. */\ndetails.card>summary{display:block;list-style:none;position:relative;margin:-14px -16px 12px;padding:9px 16px 9px 32px;background:var(--card-head);border-bottom:1px solid var(--divider);border-radius:12px 12px 0 0;font-size:.95rem;font-weight:700;color:var(--accent2);text-transform:uppercase;letter-spacing:.04em;cursor:pointer;-webkit-user-select:none;user-select:none}\ndetails.card>summary::-webkit-details-marker{display:none}\ndetails.card>summary::before{content:\"\";position:absolute;left:14px;top:50%;margin-top:-5px;border-style:solid;border-width:5px 0 5px 7px;border-color:transparent transparent transparent currentColor;transition:transform .15s}\ndetails.card[open]>summary::before{transform:rotate(90deg)}\ndetails.card:not([open])>summary{margin-bottom:-14px;border-bottom-color:transparent;border-radius:12px}\ndetails.card>summary:focus-visible{outline:2px solid var(--accent);outline-offset:-2px}\ndetails.card>summary small{text-transform:none;letter-spacing:0;color:var(--ok-dim);font-weight:400}\ndetails.card>summary .pill{float:right;color:var(--text)}\ndetails.card>summary+.frow{border-top:0}\n/* An off-screen closed card is only its title bar, so its single-column placeholder is that size. */\ndetails.card:not([open]){contain-intrinsic-size:auto 40px}\n@media (max-width:479px){details.card>summary{font-size:.8rem;letter-spacing:0}details.card>summary small{display:block}}\n/* Light in-card disclosure for secondary text, the guided setup's look: <details class=\"disclosure\"><summary>…</summary><p>…</p></details>. */\ndetails.disclosure{margin:10px 0 0}\ndetails.disclosure>summary{cursor:pointer;color:var(--accent)}\ndetails.disclosure>summary:focus-visible{outline:2px solid var(--accent);outline-offset:2px;border-radius:2px}\ndetails.disclosure p{color:var(--dim);font-size:.9rem;line-height:1.55}\n/* Profile editor surface: a toolbar of pickers and action groups, the editor pane (CodeMirror host or its\n   textarea fallback), a status line, issue rows by severity and an empty state. The CodeMirror theme itself\n   lives in the editor bundle and reads the --profile-editor-* tokens. */\n.profile-toolbar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:10px;margin:0 0 10px;background:var(--card);border:1px solid var(--card-border);border-radius:10px;box-shadow:0 6px 14px -12px var(--shadow)}\n.profile-pickers{display:flex;align-items:center;gap:8px;min-width:min(280px,100%);max-width:640px;flex:1 1 280px}\n.profile-pickers>label{flex:none;white-space:nowrap}\n.profile-toolbar select{min-width:0;max-width:100%;flex:0 1 auto;contain:paint}\n.profile-actions{display:flex;align-items:center;justify-content:flex-end;gap:12px;flex:0 1 auto;margin-left:auto;flex-wrap:wrap}\n/* A toolbar whose actions follow the picker directly instead of standing at the far edge. */\n.profile-toolbar.profile-toolbar-start .profile-actions{margin-left:0}\n.profile-action-group{display:flex;align-items:center;gap:7px;flex-wrap:wrap}\n.profile-action-group+.profile-action-group{padding-left:12px;border-left:1px solid var(--divider)}\n.profile-actions [hidden]{display:none}\n.profile-status{min-height:1.4em;margin:0 2px 10px;color:var(--text-soft)}\n.profile-status.error,.profile-status[data-kind=error]{color:var(--profile-danger-fg)}\n.profile-status.ok,.profile-status[data-kind=ok]{color:var(--profile-ok-fg)}\n.profile-editor-pane{display:flex;flex-direction:column;min-width:0;margin:0 0 14px;background:var(--card);border:1px solid var(--card-border);border-radius:12px;overflow:hidden}\n.profile-editor-head{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:9px 12px;background:var(--card-head);border-bottom:1px solid var(--divider)}\n.profile-editor-head h2{margin:0}\n.profile-editor-meta{font-size:.78rem;color:var(--dim);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}\n.profile-editor,.profile-source-fallback{height:min(60vh,640px);min-height:272px}\n.profile-editor{background:var(--input-bg2)}\n.profile-editor .cm-editor{height:100%;font-size:13px}\n.profile-editor .cm-scroller{overflow:auto;font-family:ui-monospace,SFMono-Regular,Consolas,\"Liberation Mono\",monospace;line-height:1.45}\n.profile-editor .cm-gutters{background:var(--input-bg);color:var(--dim);border-right:1px solid var(--divider)}\n.profile-editor .cm-content{caret-color:var(--text)}\n.profile-editor .cm-activeLine,.profile-editor .cm-activeLineGutter{background:var(--profile-editor-active-line)}\n.profile-editor .cm-selectionBackground{background:var(--profile-editor-selection)!important}\n.profile-editor .cm-tooltip{background:var(--card);color:var(--text);border-color:var(--border-strong)}\n.profile-source-fallback{display:block;box-sizing:border-box;width:100%;margin:0;padding:12px 16px;resize:vertical;border:0;border-radius:0;background:var(--input-bg2);color:var(--text);font:13px/1.45 ui-monospace,SFMono-Regular,Consolas,\"Liberation Mono\",monospace;tab-size:2}\n.profile-issues{display:flex;flex-direction:column;gap:7px}\n.profile-issue{border-left:3px solid var(--border-strong);padding:6px 8px;background:var(--input-bg2);border-radius:0 6px 6px 0;font-size:.84rem;overflow-wrap:anywhere}\n.profile-issue.error{border-left-color:var(--profile-issue-error)}\n.profile-issue.warning{border-left-color:var(--profile-issue-warning)}\n.profile-issue.info{border-left-color:var(--profile-issue-info)}\n.profile-issue-loc{display:block;color:var(--dim);font-size:.74rem;margin-bottom:2px}\n.profile-empty{font-size:.84rem;color:var(--dim)}\n/* Review under the editor: validation issues and the changes against the panel's active profile, side by side\n   on a wide page and stacked on a narrow one. A comparison row is the path, then before → after. */\n.profile-review{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px 16px;align-items:start}\n.profile-review>section{min-width:0}\n.profile-review h3{font-size:.76rem;text-transform:uppercase;letter-spacing:.05em;color:var(--accent2);margin:0 0 7px}\n.profile-diff{display:flex;flex-direction:column;gap:7px}\n.profile-diff-row{display:grid;grid-template-columns:minmax(90px,.8fr) minmax(0,1.2fr);gap:8px;padding:6px 0;border-bottom:1px solid var(--divider);font-size:.82rem}\n.profile-diff-row:last-child{border-bottom:0}\n.profile-diff-path{color:var(--accent);font-family:ui-monospace,SFMono-Regular,Consolas,monospace;min-width:0;overflow-wrap:anywhere}\n.profile-diff-value{min-width:0;overflow-wrap:anywhere}\n@media (max-width:857px){.profile-review{grid-template-columns:1fr}.profile-toolbar{padding:8px}.profile-actions .pbtn{text-align:center;padding-left:5px;padding-right:5px}.profile-editor,.profile-source-fallback{height:52vh;min-height:226px}.profile-editor-meta{display:none}}\n@media (max-width:520px){.profile-pickers{min-width:100%;max-width:none}.profile-actions{width:100%;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:7px;margin-left:0}.profile-action-group{display:contents}.profile-action-group+.profile-action-group{padding-left:0;border-left:0}.profile-toolbar select{font-size:.82rem}.profile-editor-head{padding:8px 10px}}\n/* Wide-page layouts used by Panel Assistant's All panels page; no Android page uses these classes. */\n/* A start-aligned toolbar: one control height, centred on its line, its picker in medium weight. */\n.profile-toolbar.profile-toolbar-start{align-items:center}\n.profile-toolbar-start select,.profile-toolbar-start .pbtn{box-sizing:border-box;height:32px}\n.profile-toolbar-start select{padding:0 8px;border-radius:6px;border:1px solid var(--border2);background:var(--input-bg2);color:var(--text);font:inherit;font-weight:600}\n.profile-toolbar-start .profile-pickers{flex:1 1 22rem;min-width:min(14rem,100%)}\n.profile-toolbar-status{flex:1 1 14rem;min-width:0;color:var(--dim);font-size:.82rem;overflow-wrap:anywhere}\n.profile-toolbar-status [data-kind=error]{color:var(--profile-danger-fg)}\n/* A compact toolbar keeps its few actions beside the picker on a phone; the picker yields the width. */\n@media (max-width:600px){.profile-toolbar-status{flex-basis:100%}}\n@media (max-width:520px){.profile-toolbar-compact .profile-pickers{flex:1 1 0;min-width:0}\n  .profile-toolbar-compact .profile-actions{width:auto;display:flex}}\n/* A disclosure whose summary is a line of facts: pill, text and summary share a baseline; open, the text\n   follows below at reading width. */\ndetails.disclosure.disclosure-line{margin:18px 0}\n.disclosure-line>summary{list-style:none}\n.disclosure-line>summary::-webkit-details-marker{display:none}\n.disclosure-line>summary .pill{vertical-align:baseline;color:var(--text);margin-right:10px}\n.disclosure-line>summary .muted{margin-right:10px}\n/* The disclosure triangle belongs to the link text and wraps with it as one unit. */\n.disclosure-line>summary>:last-child{display:inline-block;white-space:nowrap}\n.disclosure-line>summary>:last-child::before{content:\"\";display:inline-block;margin-right:6px;border-style:solid;border-width:5px 0 5px 7px;border-color:transparent transparent transparent currentColor;transition:transform .15s}\n.disclosure-line[open]>summary>:last-child::before{transform:rotate(90deg)}\n/* A disclosure with the standard gap above and below. */\ndetails.disclosure.disclosure-spaced{margin:18px 0}\n.disclosure-line>p{max-width:80ch}\n/* A filter bar: label then field, two fields of equal width on one line, wrapping when it must; on a phone\n   each label sits above its field and a button stays beside the last field. */\n.field-bar{display:grid;grid-template-columns:auto minmax(0,1fr) auto minmax(0,1fr) auto;align-items:center;gap:10px 8px;padding:10px 0}\n.field-bar>input+label{padding-left:16px}\n.field-bar>input{box-sizing:border-box;width:100%;min-width:0;height:32px;padding:0 8px;background:var(--input-bg2);border:1px solid var(--border2);border-radius:6px;color:var(--text);font:inherit}\n.field-bar>.pbtn{box-sizing:border-box;height:32px;white-space:nowrap}\n@media (max-width:900px){.field-bar{grid-template-columns:auto minmax(0,1fr) auto}.field-bar>input:first-of-type{grid-column:span 2}.field-bar>input+label{padding-left:0}}\n@media (max-width:600px){.field-bar{grid-template-columns:minmax(0,1fr) auto;gap:6px 8px}.field-bar>label{grid-column:1/-1}.field-bar>input:first-of-type{grid-column:1/-1;margin-bottom:6px}}\n/* A grid of setting rows: rows align across columns and read left to right; each cell is the name with\n   its control top-aligned at the right and the facts under the name. */\n.row-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(380px,100%),1fr));column-gap:28px}\n.row-grid>.frow{display:grid;grid-template-columns:minmax(0,1fr) auto;grid-template-rows:auto auto auto auto 1fr;gap:0 12px}\n.row-grid>.frow>.flabel{display:contents}\n.row-grid>.frow>.flabel>*{grid-column:1;min-width:0;overflow-wrap:anywhere}\n.row-grid>.frow>.fctl{grid-column:2;grid-row:1/-1;align-self:start;display:flex;flex-direction:column;align-items:flex-end;gap:6px;margin:0;width:auto;max-width:none}\n.row-grid>.frow>.fctl>select{box-sizing:border-box;width:9.5rem;height:32px;min-width:0;flex:none}\n.row-grid>.frow>.fctl>.pbtn{box-sizing:border-box;min-height:32px}\n@media (max-width:600px){.row-grid>.frow{padding:3px 0;grid-template-rows:none}\n  .row-grid>.frow>.flabel>span:first-child{min-height:0;line-height:1.15}\n  .row-grid>.frow>.flabel>small{margin-top:0;font-size:.74rem;line-height:1.15}\n  .row-grid>.frow>.flabel>:nth-child(n+3){grid-column:1/-1}\n  .row-grid>.frow>.fctl{grid-row:1/span 2}.row-grid>.frow>.fctl>select{width:auto;height:28px}\n  .row-grid>.frow>.fctl:has(>select){display:contents}\n  .row-grid>.frow>.fctl:has(>select)>select{grid-column:2;grid-row:1/span 2;justify-self:end}\n  .row-grid>.frow>.fctl:has(>select)>:not(select){grid-column:1/-1;justify-self:end;margin-top:4px}}\n/* A grid of cards: both engines lay out the same columns, cards top-aligned. */\n.card-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(400px,100%),1fr));gap:18px;align-items:start;margin:0 0 18px}\n.card-grid>.card{margin:0}\n@media (max-width:857px){.card-grid{gap:10px}}\n/* Label and value rows in a card: the value is quiet and may carry the full identifier in its title. */\n.fact-rows>.frow{padding:6px 0}\n.fact-rows>.note{margin:8px 0 2px}\n/* A group of related buttons: each as wide as its own label, wrapping from the left. */\n.frow.frow-buttons .fctl{display:flex;flex-wrap:wrap;align-items:center;justify-content:flex-start;gap:8px;width:100%;max-width:none;margin-left:0}\n.frow.frow-buttons .fctl>.pbtn{flex:0 1 auto;white-space:normal;text-align:center}\n/* A line of facts: each fact stays whole and carries its separator in front; the separator of the first fact\n   on any line falls in the clipped margin, so no line starts or ends with one. */\n.fact-line{display:block;overflow:hidden}\n.fact-run{display:block;margin-left:-1.1em}\n.fact{display:inline-block;max-width:100%;overflow-wrap:anywhere}\n.fact-sep{display:inline-block;width:1.1em;text-align:center}\n/* A field row's button matches its field's height. */\n.frow.frow-field .fctl>.pbtn{box-sizing:border-box;height:34px}\n/* A toolbar whose controls share one height. */\n.log-toolbar.log-toolbar-even select,.log-toolbar.log-toolbar-even .log-filter,.log-toolbar.log-toolbar-even .pbtn{box-sizing:border-box;height:32px;padding-top:0;padding-bottom:0}\n/* The profile editor beside its review on a wide page: the editor about 60%, the review column as tall as\n   the editor with each list scrolling inside it. */\n/* Review panes drawn as the editor pane is: bordered, with a header bar carrying the title and a body that\n   scrolls its list. Side by side under the editor, stacked on a phone. */\n.profile-review.profile-review-panes{gap:14px;margin:0 0 14px;align-items:stretch}\n.profile-review-panes>section{display:flex;flex-direction:column;min-height:0;background:var(--card);border:1px solid var(--card-border);border-radius:12px;overflow:hidden}\n.profile-review-panes>section>h3{margin:0;padding:9px 12px;background:var(--card-head);border-bottom:1px solid var(--divider);font-size:1rem;font-weight:400;text-transform:none;letter-spacing:0;color:var(--text)}\n.profile-review-panes>section>div{flex:1 1 auto;min-height:0;overflow:auto;padding:10px 12px}\n/* Under the editor, a long list scrolls inside its pane instead of lengthening the page. */\n@media (max-width:1439px){.profile-review-panes>section>div{max-height:max(240px,40vh)}}\n@media (min-width:1440px){\n  .profile-workspace{display:grid;grid-template-columns:minmax(720px,60%) minmax(0,1fr);column-gap:18px;margin:0 0 14px}\n  .profile-workspace>.profile-side{display:contents}\n  .profile-side>.note{grid-column:1/-1;grid-row:1;margin:0 0 8px}\n  .profile-side>.profile-status{grid-column:1/-1;grid-row:2}\n  .profile-workspace>.profile-editor-pane{grid-column:1;grid-row:3;margin:0}\n  .profile-side>.profile-review{grid-column:2;grid-row:3;grid-template-columns:1fr;grid-template-rows:minmax(0,1fr) minmax(0,1fr);margin:0;contain:size}}\n", u = "<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"24 32 60 45\">\n<path d=\"M28,32 h52 a4,4 0 0 1 4,4 v37 a4,4 0 0 1 -4,4 h-52 a4,4 0 0 1 -4,-4 v-37 a4,4 0 0 1 4,-4 z\" fill=\"#607D8B\"/>\n<path d=\"M29,35 h50 a2,2 0 0 1 2,2 v35 a2,2 0 0 1 -2,2 h-50 a2,2 0 0 1 -2,-2 v-35 a2,2 0 0 1 2,-2 z\" fill=\"#10284A\" stroke=\"#CFD8DC\" stroke-width=\"1\"/>\n<g transform=\"translate(42.00,42.50) scale(0.1000)\">\n<path fill=\"#F2F4F9\" d=\"M240 224.813C240 233.063 233.25 239.813 225 239.813H15C6.75 239.813 0 233.063 0 224.813V134.813C0 126.563 4.77 115.043 10.61 109.203L109.39 10.423C115.22 4.59304 124.77 4.59304 130.6 10.423L229.39 109.213C235.22 115.043 240 126.573 240 134.823V224.823V224.813Z\"/>\n<path fill=\"#18BCF2\" d=\"M229.39 109.203L130.61 10.423C124.78 4.59304 115.23 4.59304 109.4 10.423L10.61 109.203C4.78 115.033 0 126.563 0 134.813V224.813C0 233.063 6.75 239.813 15 239.813H107.27L66.64 199.183C64.55 199.903 62.32 200.313 60 200.313C48.7 200.313 39.5 191.113 39.5 179.813C39.5 168.513 48.7 159.313 60 159.313C71.3 159.313 80.5 168.513 80.5 179.813C80.5 182.143 80.09 184.373 79.37 186.463L111 218.093V102.213C104.2 98.873 99.5 91.893 99.5 83.823C99.5 72.523 108.7 63.323 120 63.323C131.3 63.323 140.5 72.523 140.5 83.823C140.5 91.893 135.8 98.873 129 102.213V183.483L160.46 152.023C159.84 150.063 159.5 147.983 159.5 145.823C159.5 134.523 168.7 125.323 180 125.323C191.3 125.323 200.5 134.523 200.5 145.823C200.5 157.123 191.3 166.323 180 166.323C177.5 166.323 175.12 165.853 172.91 165.033L129 208.943V239.823H225C233.25 239.823 240 233.073 240 224.823V134.823C240 126.573 235.23 115.053 229.39 109.213V109.203Z\"/>\n</g>\n</svg>\n", d = "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"288.90\" height=\"30\" viewBox=\"0 -30 288.90 30\">\n<path fill=\"currentColor\" d=\"M7.92 -9.56L7.92 -13.76L14 -13.76Q15.92 -13.76 17.18 -14.5Q18.44 -15.24 19.1 -16.54Q19.76 -17.84 19.76 -19.48Q19.76 -21.12 19.1 -22.42Q18.44 -23.72 17.18 -24.46Q15.92 -25.2 14 -25.2L7.92 -25.2L7.92 -29.4L13.44 -29.4Q17.08 -29.4 19.58 -28.22Q22.08 -27.04 23.38 -24.88Q24.68 -22.72 24.68 -19.8L24.68 -19.16Q24.68 -16.24 23.38 -14.08Q22.08 -11.92 19.58 -10.74Q17.08 -9.56 13.44 -9.56ZM3.92 0L3.92 -29.4L8.72 -29.4L8.72 0ZM40.64 0L40.64 -6.44L39.88 -6.44L39.88 -13.68Q39.88 -15.72 38.84 -16.74Q37.8 -17.76 35.76 -17.76Q34.64 -17.76 33.28 -17.72Q31.92 -17.68 30.6 -17.64Q29.28 -17.6 28.28 -17.52L28.28 -21.56Q29.2 -21.64 30.26 -21.7Q31.32 -21.76 32.46 -21.8Q33.6 -21.84 34.64 -21.84Q37.92 -21.84 40.08 -21Q42.24 -20.16 43.3 -18.34Q44.36 -16.52 44.36 -13.48L44.36 0ZM33.64 0.56Q31.28 0.56 29.52 -0.26Q27.76 -1.08 26.8 -2.66Q25.84 -4.24 25.84 -6.44Q25.84 -8.76 26.94 -10.28Q28.04 -11.8 30.08 -12.56Q32.12 -13.32 34.96 -13.32L40.36 -13.32L40.36 -10.24L34.84 -10.24Q32.72 -10.24 31.6 -9.22Q30.48 -8.2 30.48 -6.56Q30.48 -4.92 31.6 -3.94Q32.72 -2.96 34.84 -2.96Q36.08 -2.96 37.2 -3.42Q38.32 -3.88 39.06 -4.96Q39.8 -6.04 39.88 -8L41.08 -6.44Q40.88 -4.16 39.98 -2.62Q39.08 -1.08 37.5 -0.26Q35.92 0.56 33.64 0.56ZM49.35 0L49.35 -21.56L53.11 -21.56L53.11 -12.32L52.67 -12.32Q52.67 -15.52 53.53 -17.72Q54.39 -19.92 56.15 -21.06Q57.91 -22.2 60.51 -22.2L60.71 -22.2Q64.71 -22.2 66.67 -19.68Q68.63 -17.16 68.63 -12.32L68.63 0L63.91 0L63.91 -12.96Q63.91 -15.2 62.65 -16.56Q61.39 -17.92 59.15 -17.92Q56.87 -17.92 55.47 -16.52Q54.07 -15.12 54.07 -12.76L54.07 0ZM83.05 0.76Q80.25 0.76 78.17 -0.2Q76.09 -1.16 74.75 -2.76Q73.41 -4.36 72.75 -6.34Q72.09 -8.32 72.09 -10.4L72.09 -11.16Q72.09 -13.28 72.75 -15.26Q73.41 -17.24 74.75 -18.82Q76.09 -20.4 78.11 -21.34Q80.13 -22.28 82.81 -22.28Q86.29 -22.28 88.61 -20.76Q90.93 -19.24 92.09 -16.82Q93.25 -14.4 93.25 -11.6L93.25 -9.72L74.13 -9.72L74.13 -12.88L90.09 -12.88L88.77 -11.24Q88.77 -13.44 88.11 -15Q87.45 -16.56 86.13 -17.42Q84.81 -18.28 82.81 -18.28Q80.73 -18.28 79.33 -17.34Q77.93 -16.4 77.25 -14.72Q76.57 -13.04 76.57 -10.76Q76.57 -8.6 77.25 -6.9Q77.93 -5.2 79.37 -4.22Q80.81 -3.24 83.05 -3.24Q85.29 -3.24 86.73 -4.22Q88.17 -5.2 88.49 -6.52L92.85 -6.52Q92.41 -4.32 91.07 -2.68Q89.73 -1.04 87.69 -0.14Q85.65 0.76 83.05 0.76ZM97.03 0L97.03 -29.2L101.75 -29.2L101.75 0ZM94.19 -25.6L94.19 -29.2L101.75 -29.2L101.75 -25.6ZM111.97 0L122.21 -29.2L130.17 -29.2L140.73 0L135.77 0L126.53 -25.96L128.49 -25.04L123.65 -25.04L125.73 -25.96L116.77 0ZM118.61 -8.24L120.13 -12.4L132.37 -12.4L133.93 -8.24ZM150.93 0.68Q146.57 0.68 144.15 -1.18Q141.73 -3.04 141.61 -6.28L145.93 -6.28Q146.01 -5.08 147.17 -4.08Q148.33 -3.08 150.97 -3.08Q153.21 -3.08 154.49 -3.96Q155.77 -4.84 155.77 -6.16Q155.77 -7.36 154.81 -8.06Q153.85 -8.76 151.65 -8.96L149.53 -9.2Q146.21 -9.56 144.27 -11.14Q142.33 -12.72 142.33 -15.48Q142.33 -17.64 143.41 -19.12Q144.49 -20.6 146.39 -21.4Q148.29 -22.2 150.77 -22.2Q154.61 -22.2 156.97 -20.5Q159.33 -18.8 159.41 -15.52L155.09 -15.52Q155.05 -16.72 153.95 -17.58Q152.85 -18.44 150.77 -18.44Q148.77 -18.44 147.71 -17.64Q146.65 -16.84 146.65 -15.6Q146.65 -14.48 147.45 -13.84Q148.25 -13.2 150.05 -13L152.17 -12.8Q155.81 -12.4 157.95 -10.78Q160.09 -9.16 160.09 -6.28Q160.09 -4.2 158.93 -2.64Q157.77 -1.08 155.71 -0.2Q153.65 0.68 150.93 0.68ZM171.13 0.68Q166.77 0.68 164.35 -1.18Q161.93 -3.04 161.81 -6.28L166.13 -6.28Q166.21 -5.08 167.37 -4.08Q168.53 -3.08 171.17 -3.08Q173.41 -3.08 174.69 -3.96Q175.97 -4.84 175.97 -6.16Q175.97 -7.36 175.01 -8.06Q174.05 -8.76 171.85 -8.96L169.73 -9.2Q166.41 -9.56 164.47 -11.14Q162.53 -12.72 162.53 -15.48Q162.53 -17.64 163.61 -19.12Q164.69 -20.6 166.59 -21.4Q168.49 -22.2 170.97 -22.2Q174.81 -22.2 177.17 -20.5Q179.53 -18.8 179.61 -15.52L175.29 -15.52Q175.25 -16.72 174.15 -17.58Q173.05 -18.44 170.97 -18.44Q168.97 -18.44 167.91 -17.64Q166.85 -16.84 166.85 -15.6Q166.85 -14.48 167.65 -13.84Q168.45 -13.2 170.25 -13L172.37 -12.8Q176.01 -12.4 178.15 -10.78Q180.29 -9.16 180.29 -6.28Q180.29 -4.2 179.13 -2.64Q177.97 -1.08 175.91 -0.2Q173.85 0.68 171.13 0.68ZM184.93 0L184.93 -21.56L189.61 -21.56L189.61 0ZM181.77 -17.96L181.77 -21.56L189.61 -21.56L189.61 -17.96ZM186.45 -24.56Q185.01 -24.56 184.31 -25.32Q183.61 -26.08 183.61 -27.28Q183.61 -28.44 184.31 -29.22Q185.01 -30 186.45 -30Q187.93 -30 188.63 -29.22Q189.33 -28.44 189.33 -27.28Q189.33 -26.08 188.63 -25.32Q187.93 -24.56 186.45 -24.56ZM202.49 0.68Q198.13 0.68 195.71 -1.18Q193.29 -3.04 193.17 -6.28L197.49 -6.28Q197.57 -5.08 198.73 -4.08Q199.89 -3.08 202.53 -3.08Q204.77 -3.08 206.05 -3.96Q207.33 -4.84 207.33 -6.16Q207.33 -7.36 206.37 -8.06Q205.41 -8.76 203.21 -8.96L201.09 -9.2Q197.77 -9.56 195.83 -11.14Q193.89 -12.72 193.89 -15.48Q193.89 -17.64 194.97 -19.12Q196.05 -20.6 197.95 -21.4Q199.85 -22.2 202.33 -22.2Q206.17 -22.2 208.53 -20.5Q210.89 -18.8 210.97 -15.52L206.65 -15.52Q206.61 -16.72 205.51 -17.58Q204.41 -18.44 202.33 -18.44Q200.33 -18.44 199.27 -17.64Q198.21 -16.84 198.21 -15.6Q198.21 -14.48 199.01 -13.84Q199.81 -13.2 201.61 -13L203.73 -12.8Q207.37 -12.4 209.51 -10.78Q211.65 -9.16 211.65 -6.28Q211.65 -4.2 210.49 -2.64Q209.33 -1.08 207.27 -0.2Q205.21 0.68 202.49 0.68ZM224.09 0.28Q221.41 0.28 219.57 -0.46Q217.73 -1.2 216.77 -2.96Q215.81 -4.72 215.81 -7.72L215.85 -27.84L220.29 -27.84L220.29 -7.32Q220.29 -5.64 221.19 -4.74Q222.09 -3.84 223.73 -3.84L227.33 -3.84L227.33 0.28ZM212.25 -18.04L212.25 -21.56L227.33 -21.56L227.33 -18.04ZM243.81 0L243.81 -6.44L243.05 -6.44L243.05 -13.68Q243.05 -15.72 242.01 -16.74Q240.97 -17.76 238.93 -17.76Q237.81 -17.76 236.45 -17.72Q235.09 -17.68 233.77 -17.64Q232.45 -17.6 231.45 -17.52L231.45 -21.56Q232.37 -21.64 233.43 -21.7Q234.49 -21.76 235.63 -21.8Q236.77 -21.84 237.81 -21.84Q241.09 -21.84 243.25 -21Q245.41 -20.16 246.47 -18.34Q247.53 -16.52 247.53 -13.48L247.53 0ZM236.81 0.56Q234.45 0.56 232.69 -0.26Q230.93 -1.08 229.97 -2.66Q229.01 -4.24 229.01 -6.44Q229.01 -8.76 230.11 -10.28Q231.21 -11.8 233.25 -12.56Q235.29 -13.32 238.13 -13.32L243.53 -13.32L243.53 -10.24L238.01 -10.24Q235.89 -10.24 234.77 -9.22Q233.65 -8.2 233.65 -6.56Q233.65 -4.92 234.77 -3.94Q235.89 -2.96 238.01 -2.96Q239.25 -2.96 240.37 -3.42Q241.49 -3.88 242.23 -4.96Q242.97 -6.04 243.05 -8L244.25 -6.44Q244.05 -4.16 243.15 -2.62Q242.25 -1.08 240.67 -0.26Q239.09 0.56 236.81 0.56ZM252.52 0L252.52 -21.56L256.28 -21.56L256.28 -12.32L255.84 -12.32Q255.84 -15.52 256.7 -17.72Q257.56 -19.92 259.32 -21.06Q261.08 -22.2 263.68 -22.2L263.88 -22.2Q267.88 -22.2 269.84 -19.68Q271.8 -17.16 271.8 -12.32L271.8 0L267.08 0L267.08 -12.96Q267.08 -15.2 265.82 -16.56Q264.56 -17.92 262.32 -17.92Q260.04 -17.92 258.64 -16.52Q257.24 -15.12 257.24 -12.76L257.24 0ZM285.66 0.28Q282.98 0.28 281.14 -0.46Q279.3 -1.2 278.34 -2.96Q277.38 -4.72 277.38 -7.72L277.42 -27.84L281.86 -27.84L281.86 -7.32Q281.86 -5.64 282.76 -4.74Q283.66 -3.84 285.3 -3.84L288.9 -3.84L288.9 0.28ZM273.82 -18.04L273.82 -21.56L288.9 -21.56L288.9 -18.04Z\"/>\n</svg>\n";
function f(e) {
	return e.replace(/(^|[^\w.#])(\d*\.?\d+)rem\b/g, (e, t, n) => `${t}${+(Number(n) * 16).toFixed(4)}px`);
}
var p = "font-size:16px;font-weight:400;font-style:normal;line-height:normal;letter-spacing:normal;word-spacing:normal;text-transform:none;text-align:start;-webkit-font-smoothing:auto;-moz-osx-font-smoothing:auto;text-rendering:auto;-webkit-text-size-adjust:auto;text-size-adjust:auto;font-kerning:auto;font-feature-settings:normal;font-variation-settings:normal", m = `data:image/svg+xml,${encodeURIComponent(u)}`;
function h(e, t = "en") {
	let n = e?.version, r = e?.build;
	return typeof n != "string" || !/^[0-9A-Za-z.+-]{1,32}$/.test(n) || !Number.isSafeInteger(r) || r < 0 ? "" : s(o("sidebar", t).versionLabel, {
		version: n,
		build: r
	});
}
var g = `<div class="wiz-brand"><img class="logo" src="${m}" alt=""><span class="brand">${d.replace(/<!--[^]*?-->\s*/g, "").trim().replace("<svg ", "<svg class=\"brand-name\" role=\"img\" aria-label=\"Panel Assistant\" ")}<small class="brand-version" id="brand-version"></small></span></div>`, _ = Object.freeze(Object.values(o("journey", "en")));
function v(e) {
	return _.map((t, n) => n < e ? `<li class="done">${t}</li>` : n === e ? `<li class="current" aria-current="step">${t}</li>` : `<li>${t}</li>`).join("");
}
function y(e, t, n = document, r = "en") {
	let i = Object.values(o("journey", r)).map((e, r) => {
		let i = n.createElement("li");
		return i.textContent = e, r < t && (i.className = "done"), r === t && (i.className = "current", i.setAttribute("aria-current", "step")), i;
	});
	e.replaceChildren(...i);
}
var b = `${c}${l}
:root,:host{font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:var(--text)}
*,*::before,*::after{box-sizing:border-box}
.wiz-brand{display:flex;margin:0 0 14px}
.wiz-brand .brand{flex:0 1 auto;min-width:0}
.wiz-brand .brand-name{max-width:100%;height:auto}
/* The shared caption box (.636rem) is shorter than its 11px text, so the version touched the name's
   foot. Drop the text clear of it without growing the lock-up: the name stays on the house's edge. */
.wiz-brand .brand-version{margin:3px 0 -3px}
.wiz a.wiz-primary{display:flex;align-items:center;justify-content:center;width:100%;min-height:46px;margin-top:16px;font-size:1rem}
.bar{height:.5rem;border-radius:1rem;background:var(--divider);overflow:hidden;margin:1rem 0 .9rem}
.bar>div{height:100%;width:0;background:var(--primary);transition:width .4s ease}
@media (prefers-reduced-motion:reduce){.bar>div{transition:none}}
[hidden]{display:none!important}
`, x = /* @__PURE__ */ new Set(["marketplace", "hacs"]), S = /\/panel_assistant\/icon\.png(?:[?#]|$)/, C = /^[0-9A-Za-z.+-]{1,32}$/, w = 5, T = 200, E = {
	update: "M12,20C7.59,20 4,16.41 4,12C4,7.59 7.59,4 12,4C16.41,4 20,7.59 20,12C20,16.41 16.41,20 12,20M12,22A10,10 0 0,0 22,12A10,10 0 0,0 12,2A10,10 0 0,0 2,12A10,10 0 0,0 12,22M11,10.83V16H13V10.83L15.59,13.41L17,12L12,7L7,12L8.41,13.41L11,10.83Z",
	restart: "M12,4C14.1,4 16.1,4.8 17.6,6.3C20.7,9.4 20.7,14.5 17.6,17.6C15.8,19.5 13.3,20.2 10.9,19.9L11.4,17.9C13.1,18.1 14.9,17.5 16.2,16.2C18.5,13.9 18.5,10.1 16.2,7.7C15.1,6.6 13.5,6 12,6V10.6L7,5.6L12,0.6V4M6.3,17.6C3.7,15 3.3,11 5.1,7.9L6.6,9.4C5.5,11.6 5.9,14.4 7.8,16.2C8.3,16.7 8.9,17.1 9.6,17.4L9,19.4C8,19 7.1,18.4 6.3,17.6Z"
}, D = "\n      #update{position:relative;flex-shrink:0;display:inline-flex}\n      #update-button{position:relative;width:40px;height:40px;min-height:40px;border-radius:50%}\n      #update-button:focus-visible{outline:2px solid currentColor;outline-offset:-2px}\n      #update-dot{pointer-events:none;position:absolute;top:6px;inset-inline-end:6px;width:8px;height:8px;box-sizing:content-box;background:var(--accent-color,#ff9800);border-radius:50%;border:2px solid var(--app-header-background-color,var(--primary-color,#03a9f4))}\n      #update-pop{position:absolute;z-index:3;top:100%;inset-inline-start:0;width:340px;max-width:calc(100vw - 32px);box-sizing:border-box;padding:16px;display:flex;flex-direction:column;gap:8px;background:var(--card-background-color,#fff);color:var(--primary-text-color,#212121);border-radius:8px;box-shadow:0 2px 4px -1px rgba(0,0,0,.2),0 4px 5px rgba(0,0,0,.14),0 1px 10px rgba(0,0,0,.12);font-size:.875rem;line-height:1.45}\n      #update-pop p,#update-pop ul{margin:0}\n      #update-title{font-size:1rem;font-weight:500;overflow-wrap:anywhere}\n      #update-detail{color:var(--secondary-text-color,#727272);overflow-wrap:anywhere}\n      #update-prerelease{color:var(--secondary-text-color,#727272);overflow-wrap:anywhere}\n      #update-notes{padding-inline-start:18px;overflow-wrap:anywhere}\n      #update-actions,#update-confirm{display:flex;flex-wrap:wrap;align-items:center;justify-content:flex-end;gap:8px;margin-top:4px}\n      #update-pop a{color:var(--primary-color,#03a9f4);min-height:36px;display:inline-flex;align-items:center;padding:0 4px;margin-inline-end:auto}\n      #update-pop .pbtn{min-height:36px;padding:0 14px;white-space:nowrap}\n      #update-pop .pbtn,#update-pop a{font-size:.875rem}\n      [data-narrow] #update-pop{position:fixed;top:56px;inset-inline:16px;width:auto;max-width:none}", O = "<span id=\"update\" hidden><button id=\"update-button\" type=\"button\" aria-haspopup=\"dialog\" aria-expanded=\"false\" aria-controls=\"update-pop\"><svg viewBox=\"0 0 24 24\" aria-hidden=\"true\"><path id=\"update-icon\"/></svg><span id=\"update-dot\"></span></button><div id=\"update-pop\" role=\"dialog\" aria-labelledby=\"update-title\" hidden><p id=\"update-title\"></p><p id=\"update-detail\"></p><ul id=\"update-notes\"></ul><div id=\"update-store\" hidden><p id=\"update-prerelease\"></p><a id=\"update-store-link\"></a></div><div id=\"update-actions\"><a id=\"update-link\" target=\"_blank\" rel=\"noopener\"></a><button id=\"update-action\" class=\"pbtn primary\" type=\"button\"></button></div><div id=\"update-confirm\" hidden><button id=\"update-cancel\" class=\"pbtn\" type=\"button\"></button><button id=\"update-restart\" class=\"pbtn primary\" type=\"button\"></button></div></div></span>", k = (e) => typeof e == "string" && C.test(e) ? e : null, A = (e) => typeof e == "string" ? e.replace(/^v(?=\d)/, "") : e, ee = (e) => Number.isSafeInteger(e) && e >= 0 ? e : null;
function te(e) {
	if (!e || typeof e != "object") return null;
	let t = {
		loadedVersion: k(e.loaded_version),
		loadedBuild: ee(e.loaded_build),
		installedVersion: k(e.installed_version),
		installedBuild: ee(e.installed_build)
	};
	return Object.values(t).every((e) => e !== null) ? t : null;
}
function ne(e) {
	return Object.entries(e?.entities ?? {}).filter(([e, t]) => e.startsWith("update.") && x.has(t?.platform)).map(([e]) => e);
}
function re(e, t = ne(e), n) {
	for (let r of t) {
		if (n && e?.entities?.[r]?.platform !== n) continue;
		let t = e?.states?.[r]?.attributes?.entity_picture;
		if (typeof t == "string" && S.test(t)) return r;
	}
	return null;
}
function ie(e, t, n) {
	let r = t ? e?.states?.[t] : null;
	if (r?.state !== "on") return null;
	let i = r.attributes ?? {}, a = k(i.latest_version), o = k(i.installed_version);
	return !a || !o || A(o) !== A(n) ? null : {
		entityId: t,
		latest: a,
		installed: o,
		releaseUrl: typeof i.release_url == "string" && /^https:\/\//.test(i.release_url) ? i.release_url : null,
		installing: !!i.in_progress
	};
}
function ae(e, t) {
	return e ? {
		kind: "restart",
		...e
	} : t ? {
		kind: "update",
		...t
	} : null;
}
function oe(e) {
	if (typeof e != "string") return [];
	let t = [];
	for (let n of e.split("\n")) {
		let e = n.trim();
		if (!e || e.startsWith("#") || e.startsWith("<") || /^[-*_]{3,}$/.test(e)) continue;
		let r = e.replace(/^[-*+]\s+|^\d+\.\s+/, "").replace(/!\[[^\]]*\]\([^)]*\)/g, "").replace(/\[([^\]]*)\]\([^)]*\)/g, "$1").replace(/[*_`]/g, "").trim();
		if (r && (t.push(r.length > T ? `${r.slice(0, 199)}…` : r), t.length === w)) break;
	}
	return t;
}
var se = (e, t, n) => s(o("sidebar", e).versionLabel, {
	version: t,
	build: n
}), ce = class {
	#e;
	#t;
	#n;
	#r;
	#i;
	#a = [];
	#o = null;
	#s = null;
	#c = null;
	#l = "";
	#u = !1;
	#d = !1;
	#f = /* @__PURE__ */ new Map();
	constructor(e, { host: t, hass: n, running: r, navigate: i }) {
		this.#e = e, this.#t = t, this.#n = n, this.#r = r;
		let a = (t) => e.querySelector(`#${t}`), o = a("update"), c = a("update-button");
		o.addEventListener("mouseenter", () => this.#b(!0)), o.addEventListener("mouseleave", () => {
			this.#d || this.#b(!1);
		}), o.addEventListener("focusout", (e) => {
			e.relatedTarget && !o.contains?.(e.relatedTarget) && (this.#d = !1, this.#b(!1));
		}), c.addEventListener("click", () => {
			this.#d = !(this.#u && this.#d), this.#b(this.#d);
		}), o.addEventListener("keydown", (e) => {
			e.key === "Escape" && this.#u && (this.#d = !1, this.#b(!1), c.focus?.());
		}), a("update-store-link").addEventListener("click", (e) => {
			let t = e.currentTarget.getAttribute("href");
			!t || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || (e.preventDefault(), this.close(), i(t));
		}), a("update-action").addEventListener("click", () => this.#S()), a("update-cancel").addEventListener("click", () => {
			this.#x(!1), a("update-action").focus?.();
		}), a("update-restart").addEventListener("click", () => {
			this.#x(!1), a("update-action").focus?.(), Promise.resolve().then(() => this.#n().callService("homeassistant", "restart")).catch((e) => {
				this.#d = !0, this.#b(!0);
				let t = a("update-detail");
				t.textContent = s(this.#m().updateRestartFailed, { error: String(e?.message ?? e ?? "") }), t.hidden = !1;
			});
		});
	}
	#p = (e) => {
		e.composedPath?.().includes(this.#e.querySelector("#update")) || (this.#d = !1, this.#b(!1));
	};
	#m() {
		return o("updateIndicator", this.#n()?.language);
	}
	#h() {
		return this.#n()?.language;
	}
	close() {
		this.#d = !1, this.#b(!1);
	}
	setIntegrationStatus(e) {
		this.#o = te(e?.pending);
		let t = e?.store_prerelease;
		this.#s = [
			"on",
			"off",
			"unknown",
			"disabled"
		].includes(t?.state) ? t : null, this.refresh(), this.#_(this.#m());
	}
	refresh() {
		let e = this.#n();
		e?.entities !== this.#i && (this.#i = e?.entities, this.#a = ne(e));
		let t = re(e, this.#a, this.#s?.store), n = ae(this.#o, ie(e, t, this.#r())) ?? (this.#s ? { kind: "status" } : null), r = JSON.stringify([n, this.#h()]), i = r === this.#l;
		this.#c = n, this.#l = r;
		let a = (e) => this.#e.querySelector(`#${e}`);
		if (a("update").hidden = n === null, n === null) {
			this.#d = !1, this.#b(!1), this.#l = "";
			return;
		}
		if (i) return;
		let o = this.#m(), c = n.kind === "restart" ? o.updateRestartTitle : n.kind === "status" ? o.updateStatus : s(n.installing ? o.updateInstalling : o.updateAvailable, { version: n.latest });
		a("update-button").setAttribute("aria-label", c), a("update-icon").setAttribute("d", n.kind === "restart" ? E.restart : E.update), a("update-dot").hidden = n.kind !== "update", this.#g(n, o, c);
	}
	#g(e, t, n) {
		let r = (e) => this.#e.querySelector(`#${e}`);
		r("update-title").textContent = n;
		let i = r("update-link");
		i.textContent = t.updateNotes, i.hidden = e.kind !== "update" || !e.releaseUrl, i.hidden ? i.removeAttribute("href") : i.setAttribute("href", e.releaseUrl);
		let a = r("update-action");
		a.textContent = e.kind === "restart" ? t.updateRestart : t.updateInstall, a.hidden = e.kind === "status" || e.kind === "update" && e.installing, r("update-cancel").textContent = t.updateCancel, r("update-restart").textContent = t.updateRestartNow, this.#x(!1), this.#_(t), this.#v();
	}
	#_(e) {
		let t = (e) => this.#e.querySelector(`#${e}`), { state: n, url: r } = this.#s ?? {};
		t("update-store").hidden = !n || !t("update-confirm").hidden, t("update-prerelease").textContent = {
			on: e.updatePrereleaseOn,
			off: e.updatePrereleaseOff,
			unknown: e.updatePrereleaseUnknown,
			disabled: e.updatePrereleaseDisabled
		}[n] ?? "";
		let i = t("update-store-link");
		i.textContent = n === "disabled" ? e.updateOpenHacsDevice : e.updateOpenStore, i.hidden = typeof r != "string" || !/^\/(?!\/)[^\\\s]*$/.test(r), i.hidden ? i.removeAttribute("href") : i.setAttribute("href", r);
	}
	#v() {
		let e = this.#e.querySelector("#update-notes"), t = this.#c, n = t?.kind === "update" ? this.#f.get(`${t.entityId} ${t.latest}`) ?? [] : [];
		e.replaceChildren(...n.map((e) => {
			let t = document.createElement("li");
			return t.textContent = e, t;
		})), e.hidden = n.length === 0;
	}
	#y() {
		let e = this.#c;
		if (e?.kind !== "update") return;
		let t = `${e.entityId} ${e.latest}`;
		this.#f.has(t) || (this.#f.set(t, []), Promise.resolve().then(() => this.#n()?.callWS?.({
			type: "update/release_notes",
			entity_id: e.entityId
		})).then((e) => {
			this.#f.set(t, oe(e)), this.#v();
		}).catch(() => {
			this.#f.delete(t);
		}));
	}
	#b(e) {
		let t = (e) => this.#e.querySelector(`#${e}`), n = this.#u;
		this.#u = e && this.#c !== null, this.#u !== n && (this.#u ? window.addEventListener("pointerdown", this.#p, !0) : window.removeEventListener("pointerdown", this.#p, !0)), t("update-pop").hidden = !this.#u, t("update-button").setAttribute("aria-expanded", String(this.#u)), this.#u ? this.#y() : this.#x(!1);
	}
	#x(e) {
		let t = (e) => this.#e.querySelector(`#${e}`);
		t("update-confirm").hidden = !e, t("update-actions").hidden = e || this.#c?.kind === "status", t("update-store").hidden = e || !this.#s;
		let n = this.#c, r = this.#m(), i = this.#h(), a = e ? r.updateRestartConfirm : n?.kind === "restart" ? s(r.updateRestartDetail, {
			installed: se(i, n.installedVersion, n.installedBuild),
			loaded: se(i, n.loadedVersion, n.loadedBuild)
		}) : n?.installed ? s(r.updateCurrent, { version: n.installed }) : "";
		t("update-detail").textContent = a, t("update-detail").hidden = !a;
	}
	#S() {
		let e = this.#c;
		e?.kind === "restart" ? (this.#d = !0, this.#x(!0), this.#e.querySelector("#update-restart").focus?.()) : e?.kind === "update" && (this.#d = !1, this.#b(!1), this.#t.dispatchEvent(new CustomEvent("hass-more-info", {
			bubbles: !0,
			composed: !0,
			detail: { entityId: e.entityId }
		})));
	}
}, le = `/panel_assistant/usb/profile-editor/codemirror.js?v=${Object.freeze({
	repository: "panel-assistant/android",
	commit: "07e9568089f07568feded2960c6f68878c44d2f3",
	sha256: {
		"codemirror.js": "7b91f61c2ad86c49387c9222055595f0f9229f71bb435f99acb78e310beebcd1",
		"LICENSE.txt": "b397b483bd014c66b49328713f652f4be9247af965b20812549502d9a6215f11",
		"NOTICE.txt": "782ea9c58bb3e884bd3886b9141d4c681df01eeed0f9e9c0ac4081a05fc4dd2b"
	}
}).sha256["codemirror.js"].slice(0, 16)}`, ue = null;
function de(e = le) {
	return globalThis.ProfileCodeEditor?.create ? Promise.resolve(globalThis.ProfileCodeEditor) : (ue ??= new Promise((t) => {
		try {
			let n = document.createElement("script");
			n.src = e, n.async = !0, n.addEventListener("load", () => t(globalThis.ProfileCodeEditor?.create ? globalThis.ProfileCodeEditor : null)), n.addEventListener("error", () => t(null)), document.head.append(n);
		} catch {
			t(null);
		}
	}).then((e) => (e || (ue = null), e)), ue);
}
function fe(e, t = {}) {
	let { codeEditor: n, textarea: r, label: i, ...a } = t;
	if (n?.create) try {
		return n.create(e, a);
	} catch {}
	let o = r ?? document.createElement("textarea");
	return r || (o.id = "pr-yaml", i && o.setAttribute("aria-label", i), e.append(o)), o.spellcheck = !1, o.readOnly = a.readOnly !== !1, o.value = String(a.value ?? ""), o.addEventListener("input", () => a.onChange?.(o.value)), {
		getValue: () => o.value,
		setValue: (e) => {
			o.value = String(e ?? "");
		},
		setReadOnly: (e) => {
			o.readOnly = !!e;
		},
		setSchema() {},
		setTheme() {},
		setDiagnostics() {},
		focus: () => o.focus()
	};
}
// src/dom-update.mjs
function j(e, t) {
	let n = String(t ?? "");
	e.textContent !== n && (e.textContent = n);
}
function M(e, t, n) {
	n == null || n === !1 ? e.getAttribute(t) !== null && e.removeAttribute(t) : e.getAttribute(t) !== String(n) && e.setAttribute(t, String(n));
}
function N(e, t) {
	e.hidden !== !!t && (e.hidden = !!t);
}
function P(e, t) {
	e.disabled !== !!t && (e.disabled = !!t);
}
function F(e, t, n, r, i) {
	let a = /* @__PURE__ */ new Map();
	for (let t of e.children) t.rowKey !== void 0 && a.set(t.rowKey, t);
	let o = t.map((e) => {
		let t = n(e), o = r(e), s = a.get(t);
		return a.delete(t), s && s.rowSignature === o || (s = i(e, () => s.item), s.rowKey = t, s.rowSignature = o), s.item = e, s;
	}), s = Array.from(e.children);
	return (s.length !== o.length || o.some((e, t) => s[t] !== e)) && e.replaceChildren(...o), o;
}
// src/panel-backups.mjs
var pe = "panel_assistant/panel_backups", me = {
	scheduled: "triggerScheduled",
	change: "triggerChange",
	before_update: "triggerBeforeUpdate",
	before_restore: "triggerBeforeRestore",
	manual: "triggerManual"
}, he = {
	stored: "checkStored",
	unchanged: "checkUnchanged",
	failed: "checkFailed"
}, ge = /* @__PURE__ */ new Map([
	["pending", "reclaimPending"],
	["reclaimed", "reclaimCompleted"],
	["retained", "reclaimRetained"],
	["failed", "reclaimFailed"]
]), _e = /* @__PURE__ */ new Map([
	["busy", "reclaimBusy"],
	["offline", "reclaimOffline"],
	["unsupported", "reclaimUnsupported"],
	["changed", "reclaimChanged"],
	["local-recovery-required", "reclaimLocalRecovery"],
	["ambiguous", "reclaimAmbiguous"],
	["delete-failed", "reclaimDeleteFailed"],
	["read-only-storage", "reclaimReadOnly"],
	["expired", "reclaimExpired"],
	["central-recovery-unavailable", "reclaimCentralUnavailable"],
	["transfer-failed", "reclaimTransferFailed"]
]), ve = "<div id=\"all-backups\" hidden>\n  <p id=\"pb-intro\" class=\"note note-measure\"></p>\n  <p id=\"pb-status\" class=\"muted\" role=\"status\" aria-live=\"polite\" hidden></p>\n  <div id=\"pb-panels\" class=\"cards\"></div>\n</div>", ye = { "pb-intro": "intro" }, be = (e) => {
	let t = Date.parse(e ?? "");
	return Number.isNaN(t) ? null : t;
};
function I(e, t, n) {
	let r = be(e);
	if (r === null) return String(e ?? "");
	let i = new Date(r).getFullYear() === (/* @__PURE__ */ new Date()).getFullYear() ? {} : { year: "numeric" };
	try {
		return new Intl.DateTimeFormat(t || void 0, n ?? {
			month: "short",
			day: "numeric",
			...i,
			hour: "numeric",
			minute: "2-digit"
		}).format(r);
	} catch {
		return new Date(r).toLocaleString();
	}
}
function xe(e, t) {
	let n = Number(e) || 0, [r, i] = n < 1e3 ? ["byte", n] : n < 1e6 ? ["kilobyte", n / 1e3] : ["megabyte", n / 1e6];
	try {
		return new Intl.NumberFormat(t || void 0, {
			style: "unit",
			unit: r,
			maximumFractionDigits: 1
		}).format(i);
	} catch {
		return `${i.toFixed(1)} ${r}`;
	}
}
function Se(e) {
	return (Array.isArray(e) ? e : []).filter((e) => he[e?.event] && be(e.at) !== null).reduce((e, t) => !e || be(t.at) > be(e.at) ? t : e, null);
}
var Ce = (e) => [...Array.isArray(e) ? e : []].sort((e, t) => (be(t.taken_at) ?? 0) - (be(e.taken_at) ?? 0));
function we(e, t) {
	let n = e.find((e) => e.entry_id === t)?.profile ?? null;
	return e.filter((e) => e.entry_id !== t && e.snapshots.length && (n === null || e.profile === null || e.profile === n)).map((e) => ({
		panel: e,
		snapshots: Ce(e.snapshots)
	}));
}
function Te(e) {
	return Array.isArray(e?.panels) ? e.panels.filter((e) => e && typeof e.entry_id == "string").map((e) => ({
		entry_id: e.entry_id,
		name: typeof e.name == "string" && e.name ? e.name : e.entry_id,
		removed_at: typeof e.removed_at == "string" ? e.removed_at : null,
		stored_bytes: Number(e.stored_bytes) || 0,
		delete_after: typeof e.delete_after == "string" ? e.delete_after : null,
		profile: typeof e.profile == "string" && e.profile ? e.profile : null,
		snapshots: Ce((Array.isArray(e.snapshots) ? e.snapshots : []).filter((e) => e && typeof e.id == "string")),
		log: Array.isArray(e.log) ? e.log : [],
		registered: e.registered !== !1,
		reclaim: e.reclaim,
		recovery_files: Array.isArray(e.recovery_files) ? e.recovery_files.filter((e) => typeof e?.digest == "string" && /^[a-f0-9]{64}$/.test(e.digest)) : [],
		automatic_backups_available: e.automatic_backups_available !== !1
	})) : null;
}
function L(e, t = {}, n) {
	let r = document.createElement(e);
	for (let [e, n] of Object.entries(t)) r.setAttribute(e, n);
	return n !== void 0 && (r.textContent = n), r;
}
var R = (e, t, n) => {
	let r = L("button", {
		class: t ? `pbtn ${t}` : "pbtn",
		type: "button"
	}, e);
	return r.addEventListener("click", n), r;
};
function Ee(e, t) {
	let n = [];
	if (!e || typeof e != "object") return n;
	let r = (e, r) => {
		Number.isInteger(r) && n.push(s(t[e], { count: r }));
	};
	r("previewSettings", e.config_keys), e.profile_revisions > 0 && r("previewProfiles", e.profile_revisions), e.wake_words > 0 && r("previewWakeWords", e.wake_words), (Number(e.companion_files) > 0 || typeof e.companion_pkg == "string" && e.companion_pkg) && n.push(t.previewCompanion);
	let i = (e) => (Array.isArray(e) ? e : []).map(String).filter(Boolean);
	i(e.config_skipped).length && n.push(s(t.previewSkipped, { items: i(e.config_skipped).join(", ") }));
	for (let t of i(e.config_warnings)) n.push(t);
	return e.profile_restart_required === !0 && n.push(t.previewRestart), e.state_unavailable === !0 && n.push(t.previewStateUnavailable), n;
}
var De = class {
	#e;
	#t;
	#n = !1;
	#r = null;
	#i = !1;
	#a = 0;
	#o = /* @__PURE__ */ new Map();
	#s = /* @__PURE__ */ new Set();
	#c = /* @__PURE__ */ new Set();
	#l = /* @__PURE__ */ new Map();
	#u = null;
	#d = (e) => this.#e.querySelector(`#${e}`);
	constructor(e, t) {
		this.#e = e, this.#t = t;
	}
	get #f() {
		let e = this.#t.hass();
		return e?.locale?.language ?? e?.language;
	}
	get #p() {
		return o("backups", this.#t.hass()?.language);
	}
	show() {
		let e = !this.#n;
		this.#n = !0, e && this.load(), this.render();
	}
	hide() {
		this.#n = !1, this.#a++, this.render();
	}
	async load() {
		let e = this.#t.hass();
		if (!this.#n || !e?.callWS) return;
		let t = ++this.#a;
		try {
			let n = Te(await e.callWS({ type: pe }));
			if (t !== this.#a) return;
			this.#r = n ?? this.#r, this.#i = !n;
		} catch {
			if (t !== this.#a) return;
			this.#i = !0;
		}
		this.render();
	}
	#m(e) {
		return this.#r?.find((t) => t.entry_id === e);
	}
	#h(e, t, n, r = {}) {
		this.#o.set(e, {
			kind: t,
			key: n,
			values: r
		}), this.render();
	}
	async #g(e) {
		this.#h(e, "busy", "backingUp");
		try {
			await this.#t.hass().callWS({
				type: `${pe}/back_up`,
				entry_id: e
			}), this.#o.set(e, {
				kind: "ok",
				key: "backedUp",
				values: {}
			});
		} catch (t) {
			this.#o.set(e, {
				kind: "error",
				key: t?.code === "panel_busy" ? "panelBusy" : "backUpFailed",
				values: {}
			});
		}
		await this.load();
	}
	async #_(e, t) {
		let n = this.#p;
		if (window.confirm(s(n.deleteConfirm, { time: I(t.taken_at, this.#f) }))) {
			try {
				await this.#t.hass().callWS({
					type: `${pe}/delete`,
					entry_id: e,
					snapshot_id: t.id
				}), this.#o.set(e, {
					kind: "ok",
					key: "deleted",
					values: {}
				});
			} catch (t) {
				let n = t?.code === "panel_backup_pinned" ? "backupPinned" : t?.code === "panel_backup_not_found" ? "notKept" : "deleteFailed";
				this.#o.set(e, {
					kind: "error",
					key: n,
					values: {}
				});
			}
			await this.load();
		}
	}
	async #v(e, t, n) {
		let r = this.#t.hass();
		try {
			let i = await r.fetchWithAuth(`/api/${pe}/${encodeURIComponent(e)}/${t}`);
			if (!i.ok) throw Error(String(i.status));
			let a = URL.createObjectURL(await i.blob()), o = L("a", {
				href: a,
				download: n
			});
			this.#e.append?.(o), o.click(), o.remove?.(), setTimeout(() => URL.revokeObjectURL(a), 1e3);
		} catch {
			this.#h(e, "error", "downloadFailed");
		}
	}
	async #y(e, t, n) {
		let r = this.#m(t)?.snapshots.find((e) => e.id === n);
		if (!r || this.#u?.phase === "applying") return;
		let i = {
			target: e,
			source: t,
			snapshot: r,
			phase: "previewing"
		};
		this.#u = i, this.render();
		try {
			let n = await this.#t.hass().callWS({
				type: `${pe}/restore`,
				entry_id: e,
				source_entry_id: t,
				snapshot_id: r.id,
				dry_run: !0
			});
			if (this.#u !== i) return;
			Object.assign(i, {
				phase: "preview",
				lines: Ee(n, this.#p)
			});
		} catch (e) {
			if (this.#u !== i) return;
			Object.assign(i, {
				phase: "error",
				...e?.code === "panel_backup_not_found" ? {
					key: "notKept",
					values: {}
				} : e?.code === "panel_busy" ? {
					key: "panelBusy",
					values: {}
				} : {
					key: "previewFailed",
					values: {}
				}
			});
		}
		this.render();
	}
	async #b() {
		let e = this.#u;
		if (e?.phase === "preview") {
			e.phase = "applying", this.render();
			try {
				if (await this.#t.hass().callWS({
					type: `${pe}/restore`,
					entry_id: e.target,
					source_entry_id: e.source,
					snapshot_id: e.snapshot.id,
					dry_run: !1
				}), this.#u !== e) return;
				e.phase = "started";
			} catch (t) {
				if (this.#u !== e) return;
				Object.assign(e, {
					phase: "error",
					...this.#x(t)
				});
			}
			await this.load(), this.render();
		}
	}
	#x(e) {
		return e?.code === "panel_backup_not_found" ? {
			key: "notKept",
			values: {}
		} : e?.code === "panel_backup_failed" ? {
			key: "restoreNotBackedUp",
			values: {}
		} : e?.code === "panel_not_connected" ? {
			key: "notConnected",
			values: {}
		} : e?.code === "panel_busy" ? {
			key: "panelBusy",
			values: {}
		} : e?.code === "panel_restore_failed" && e?.message ? {
			key: "restoreRefused",
			values: { reason: e.message }
		} : {
			key: "restoreFailed",
			values: {}
		};
	}
	#S() {
		this.#u && this.#l.delete(this.#u.target), this.#u = null, this.render();
	}
	render() {
		if (N(this.#d("all-backups"), !this.#n), !this.#n) return;
		let e = this.#p;
		for (let [t, n] of Object.entries(ye)) j(this.#d(t), e[n]);
		let t = this.#d("pb-status"), n = this.#i ? "loadFailed" : this.#r === null ? "loading" : this.#r.length ? "" : "noPanels";
		j(t, n ? e[n] : ""), M(t, "data-kind", this.#i ? "error" : null), N(t, !n);
		let r = this.#r ?? [], i = this.#f;
		F(this.#d("pb-panels"), r, (e) => e.entry_id, (t) => JSON.stringify([
			t,
			this.#o.get(t.entry_id),
			this.#u?.target === t.entry_id ? this.#u : null,
			t.registered && !t.removed_at ? we(r, t.entry_id) : null,
			this.#s.has(t.entry_id),
			this.#c.has(t.entry_id),
			e.intro,
			i
		]), (t) => this.#C(t, r, e, i));
	}
	#C(e, t, n, r) {
		let i = e.registered && !e.removed_at, a = L("section", {
			class: "card",
			"data-entry": e.entry_id
		}), o = L("h2", {}, e.name);
		i || o.append(L("span", { class: "pill" }, n.removed)), a.append(o);
		let c = e.snapshots[0], l = L("div", { class: "frow frow-action" }), u = L("div", { class: "flabel" });
		(c || i) && u.append(L("span", {}, c ? s(n.lastBackup, {
			time: I(c.taken_at, r),
			reason: n[me[c.trigger]] ?? c.trigger
		}) : n.noBackups));
		let d = Se(e.log);
		(i || d) && u.append(L("small", {}, d ? s(n[he[d.event]], { time: I(d.at, r) }) : n.notChecked)), e.snapshots.length && u.append(L("small", {}, s(n.spaceUsed, { size: xe(e.stored_bytes, r) }))), e.removed_at && e.delete_after ? u.append(L("small", {}, s(n.removedNote, {
			removed: I(e.removed_at, r, { dateStyle: "medium" }),
			due: I(e.delete_after, r, { dateStyle: "medium" })
		}))) : i && !e.automatic_backups_available ? u.append(L("small", {}, n.automaticBackupsUnavailable)) : i && !c && u.append(L("small", {}, n.whenBackedUp));
		let f = ge.get(e.reclaim?.status);
		if (f) {
			e.reclaim.reason !== "unsupported" && u.append(L("small", {}, n[f])), e.reclaim.reclaimed_bytes > 0 && u.append(L("small", {}, s(n.reclaimBytes, { size: xe(e.reclaim.reclaimed_bytes, r) })));
			let t = _e.get(e.reclaim.reason);
			t && u.append(L("small", {}, n[t]));
		}
		if (l.append(u), i) {
			let t = L("div", { class: "fctl" }), r = this.#o.get(e.entry_id)?.kind === "busy", i = R(n.backUpNow, "", () => {
				r || this.#g(e.entry_id);
			});
			i.disabled = r, t.append(i), l.append(t);
		}
		(u.children.length || i) && a.append(l);
		let p = this.#o.get(e.entry_id);
		if (p) {
			let e = L("p", {
				class: "muted",
				role: "status",
				"aria-live": "polite",
				"data-kind": p.kind
			}, s(n[p.key], p.values));
			a.append(e);
		}
		if (e.snapshots.length) {
			let t = L("details", { class: "disclosure" });
			t.open = this.#s.has(e.entry_id), t.addEventListener("toggle", () => {
				t.open ? this.#s.add(e.entry_id) : this.#s.delete(e.entry_id);
			}), t.append(L("summary", {}, s(e.snapshots.length === 1 ? n.backupsOne : n.backupsMany, { count: e.snapshots.length })));
			let i = L("div", { class: "fact-rows" });
			for (let t of e.snapshots) {
				i.append(this.#w(e, t, n, r));
				let a = this.#u;
				a?.target === e.entry_id && a.source === e.entry_id && a.snapshot.id === t.id && i.append(this.#E(e, n, r));
			}
			t.append(i), a.append(t);
		}
		e.recovery_files.length && a.append(this.#T(e, n, r));
		let m = i ? we(t, e.entry_id) : [];
		if (m.length) {
			let t = L("div", { class: "frow frow-action" }), i = `pb-source-${e.entry_id}`, o = L("div", { class: "flabel" }), c = L("span");
			c.append(L("label", { for: i }, n.fromAnother)), o.append(c, L("small", {}, n.fromAnotherHelp));
			let l = L("div", { class: "fctl" }), u = L("select", { id: i });
			u.append(L("option", { value: "" }, n.chooseBackup));
			for (let { panel: e, snapshots: t } of m) {
				let i = L("optgroup", { label: e.removed_at ? s(n.removedPanelName, { panel: e.name }) : e.name });
				for (let a of t) i.append(L("option", { value: `${e.entry_id}\n${a.id}` }, `${I(a.taken_at, r)} · ${n[me[a.trigger]] ?? a.trigger}`));
				u.append(i);
			}
			u.value = this.#l.get(e.entry_id) ?? "", u.addEventListener("change", (t) => {
				let n = String(t?.target?.value ?? u.value ?? "");
				n ? this.#l.set(e.entry_id, n) : this.#l.delete(e.entry_id);
				let [r, i] = n.split("\n");
				r && i ? this.#y(e.entry_id, r, i) : this.#u?.target === e.entry_id && this.#u.phase !== "applying" && this.#S();
			}), l.append(u), t.append(o, l), a.append(t);
		}
		return this.#u?.target === e.entry_id && this.#u.source !== e.entry_id && a.append(this.#E(e, n, r)), a;
	}
	#w(e, t, n, r) {
		let i = L("div", {
			class: "frow frow-action",
			"data-snapshot": t.id
		}), a = L("div", { class: "flabel" });
		a.append(L("span", {}, I(t.taken_at, r)));
		let o = [n[me[t.trigger]] ?? t.trigger];
		Number.isInteger(t.version_code) && o.push(s(n.appBuild, { build: t.version_code })), o.push(xe(t.archive_size, r)), a.append(L("small", {}, o.join(" · ")));
		let c = L("div", { class: "fctl" });
		return c.append(R(n.download, "", () => this.#v(e.entry_id, encodeURIComponent(t.id), `panel-backup-${t.id}.zip`))), e.registered && !e.removed_at && c.append(R(n.restore, "", () => this.#y(e.entry_id, e.entry_id, t.id))), c.append(R(n.delete, "danger", () => this.#_(e.entry_id, t))), i.append(a, c), i;
	}
	#T(e, t, n) {
		let r = L("details", { class: "disclosure" });
		r.open = this.#c.has(e.entry_id), r.addEventListener("toggle", () => {
			r.open ? this.#c.add(e.entry_id) : this.#c.delete(e.entry_id);
		}), r.append(L("summary", {}, t.recoveryFiles), L("p", { class: "muted" }, t.recoveryFilesHelp));
		let i = L("div", { class: "fact-rows" });
		for (let r of e.recovery_files) {
			let a = L("div", { class: "frow frow-action" }), o = L("div", { class: "flabel" });
			o.append(L("span", {}, I(r.stored_at, n)), L("small", {}, `${r.digest.slice(0, 12)} · ${xe(r.size, n)}`));
			let s = L("div", { class: "fctl" });
			s.append(R(t.download, "", () => this.#v(e.entry_id, `recovery/${r.digest}`, `panel-recovery-${r.digest}.sqlite`))), a.append(o, s), i.append(a);
		}
		return r.append(i), r;
	}
	#E(e, t, n) {
		let r = this.#u, i = this.#m(r.source), a = {
			panel: e.name,
			source: i?.name ?? r.source,
			time: I(r.snapshot.taken_at, n)
		}, o = L("div", {
			class: "notice",
			role: "status",
			"aria-live": "polite",
			"data-phase": r.phase
		}), c = L("div", { class: "notice-text" }), l = r.source === r.target ? t.restoreTitle : t.restoreTitleOther;
		c.append(L("div", { class: "notice-title" }, s(l, a)));
		let u = (e) => c.append(L("div", { class: "notice-detail" }, s(t[e], {
			...a,
			...r.values ?? {}
		}))), d = L("div", { class: "notice-action" });
		if (r.phase === "previewing") u("previewing");
		else if (r.phase === "preview") {
			for (let e of r.lines.length ? r.lines : [t.previewNoSummary]) c.append(L("div", {}, e));
			u("restoreSafety"), d.append(R(t.restoreNow, "primary", () => this.#b()), R(t.cancel, "", () => this.#S()));
		} else r.phase === "applying" ? u("restoring") : r.phase === "started" ? (u("restoreStarted"), d.append(R(t.close, "", () => this.#S()))) : (u(r.key), d.append(R(t.close, "", () => this.#S())));
		return o.append(c), d.children.length && o.append(d), o;
	}
}, Oe = "<div id=\"all-profiles\" hidden>\n<p id=\"pr-storage\" class=\"pr-warning\" role=\"alert\" hidden></p>\n<details id=\"pr-panels-section\" class=\"card\" open>\n  <summary><span id=\"pr-panels-title\"></span><span class=\"pill\"><small id=\"pr-panels-count\"></small><span id=\"pr-panels-attention\" class=\"pr-attention\"></span></span></summary>\n  <p id=\"pr-panels-help\" class=\"note\"></p>\n  <div class=\"pr-prow pr-prow-head\" aria-hidden=\"true\"><span id=\"pr-col-panel\"></span><span id=\"pr-col-profile\"></span><span id=\"pr-col-state\"></span></div>\n  <div id=\"pr-panels\" class=\"pr-panels\"></div>\n  <p id=\"pr-discovery\" class=\"note\" role=\"status\" hidden></p>\n</details>\n<section id=\"pr-edit-section\" class=\"card\">\n  <h2><span class=\"pr-step\" data-step=\"1\"></span><span id=\"pr-title\"></span></h2>\n  <div class=\"frow frow-field\"><label id=\"pr-library-label\" class=\"flabel\" for=\"pr-library\"></label><div class=\"fctl\"><select id=\"pr-library\"></select><button id=\"pr-fork\" class=\"pbtn\" type=\"button\"></button><button id=\"pr-new\" class=\"pbtn\" type=\"button\"></button></div></div>\n  <p id=\"pr-source\" class=\"note\"></p>\n  <div class=\"pr-editor-head\"><label id=\"pr-yaml-label\" for=\"pr-yaml\"></label><button id=\"pr-expand\" class=\"pbtn\" type=\"button\" aria-controls=\"pr-full\"></button></div>\n  <div id=\"pr-editor-home\"><div id=\"pr-editor-frame\" class=\"pr-editor-frame\">\n    <div id=\"pr-editor\" class=\"profile-editor\" hidden></div>\n    <textarea id=\"pr-yaml\" class=\"profile-source-fallback\" spellcheck=\"false\" autocomplete=\"off\"></textarea>\n  </div></div>\n  <div id=\"pr-grip\" class=\"pr-grip\" role=\"separator\" aria-orientation=\"horizontal\" aria-controls=\"pr-editor-frame\" tabindex=\"0\"><span class=\"pr-grip-bar\"></span><span id=\"pr-grip-label\"></span></div>\n  <div class=\"pr-edit-foot\"><div class=\"fctl\"><button id=\"pr-discard\" class=\"pbtn\" type=\"button\"></button><button id=\"pr-delete\" class=\"pbtn danger\" type=\"button\"></button></div><span id=\"pr-library-size\" class=\"note\" hidden></span></div>\n</section>\n<div class=\"card-grid pr-pair\">\n<section id=\"pr-check-section\" class=\"card\">\n  <h2><span class=\"pr-step\" data-step=\"2\"></span><span id=\"pr-check-title\"></span></h2>\n  <div class=\"frow frow-field\"><label id=\"pr-target-label\" class=\"flabel\" for=\"pr-target\"></label><div class=\"fctl\"><select id=\"pr-target\"></select><button id=\"pr-validate\" class=\"pbtn primary\" type=\"button\"></button></div></div>\n  <p id=\"pr-check-help\" class=\"note\"></p>\n  <p id=\"pr-validate-note\" class=\"note\" hidden></p>\n  <p id=\"pr-status\" class=\"profile-status\" role=\"status\" aria-live=\"polite\"></p>\n  <div class=\"pr-result\"><div id=\"pr-issues\" class=\"profile-issues\" aria-live=\"polite\"></div><div id=\"pr-diff\" class=\"profile-diff\" aria-live=\"polite\"></div></div>\n</section>\n<section id=\"pr-send-section\" class=\"card\">\n  <h2><span class=\"pr-step\" data-step=\"3\"></span><span id=\"pr-send-title\"></span></h2>\n  <div class=\"pr-send\">\n    <div class=\"pr-send-row\"><div><button id=\"pr-save\" class=\"pbtn primary\" type=\"button\"></button></div><p id=\"pr-save-impact\"></p></div>\n    <div class=\"pr-send-row\"><div><button id=\"pr-assign-panel\" class=\"pbtn\" type=\"button\"></button></div><p id=\"pr-assign-panel-help\"></p></div>\n    <div class=\"pr-send-row\"><div><button id=\"pr-assign-type\" class=\"pbtn\" type=\"button\"></button></div><p id=\"pr-assign-type-help\"></p><div id=\"pr-type-pick\" class=\"pr-type-pick\" hidden><select id=\"pr-type\" hidden></select></div></div>\n  </div>\n</section>\n</div>\n<div class=\"card-grid pr-pair\">\n<details id=\"pr-delivery-section\" class=\"card\" open>\n  <summary><span id=\"pr-deliver-title\"></span> <small id=\"pr-deliver-sub\"></small></summary>\n  <div class=\"frow frow-field\"><label id=\"pr-tools-label\" class=\"flabel\" for=\"pr-tools-target\"></label><div class=\"fctl\"><select id=\"pr-tools-target\"></select><button id=\"pr-inspect\" class=\"pbtn\" type=\"button\"></button></div></div>\n  <p id=\"pr-installed-title\" class=\"pr-quiet\"></p>\n  <div id=\"pr-installed\" class=\"pr-installed\" aria-live=\"polite\"></div>\n  <p id=\"pr-facts\" class=\"note\" hidden></p>\n  <details class=\"disclosure\"><summary id=\"pr-detail-label\"></summary><pre id=\"pr-detail\" class=\"wiz-preview\"></pre></details>\n</details>\n<details id=\"pr-recovery-section\" class=\"card\" open>\n  <summary><span id=\"pr-recovery-title\"></span> <small id=\"pr-recovery-sub\"></small></summary>\n  <p id=\"pr-recovery-for\" class=\"note\"></p>\n  <div class=\"frow frow-action frow-buttons\"><div class=\"fctl\"><button id=\"pr-select_auto\" class=\"pbtn\" type=\"button\"></button><button id=\"pr-rollback\" class=\"pbtn\" type=\"button\"></button></div></div>\n  <p id=\"pr-central-recovery-note\" class=\"note\" hidden></p>\n  <div class=\"frow frow-field\"><label id=\"pr-recovery-label\" class=\"flabel\" for=\"pr-recovery\"></label><div class=\"fctl\"><select id=\"pr-recovery\"></select><button id=\"pr-open-copy\" class=\"pbtn\" type=\"button\"></button></div></div>\n  <p id=\"pr-recovery-note\" class=\"note\"></p>\n</details>\n</div>\n<div id=\"pr-full\" class=\"pr-full\" role=\"dialog\" aria-modal=\"true\" aria-labelledby=\"pr-full-title\" tabindex=\"-1\" hidden>\n  <div class=\"pr-full-bar\"><b id=\"pr-full-title\"></b><span id=\"pr-full-status\" class=\"pr-quiet\" role=\"status\"></span><button id=\"pr-full-check\" class=\"pbtn\" type=\"button\"></button><button id=\"pr-full-save\" class=\"pbtn primary\" type=\"button\"></button><button id=\"pr-full-close\" class=\"pbtn\" type=\"button\"></button></div>\n  <div id=\"pr-full-home\" class=\"pr-full-home\"></div>\n</div>\n</div>", ke = {
	title: "editSection",
	"library-label": "profileMenu",
	new: "new",
	fork: "fork",
	discard: "discard",
	delete: "deleteVersion",
	"yaml-label": "yaml",
	save: "save",
	"target-label": "checkOn",
	validate: "check",
	"check-title": "checkSection",
	"check-help": "checkHelp",
	"send-title": "sendSection",
	"panels-title": "panelsSection",
	"panels-help": "panelsHelp",
	"col-panel": "columnPanel",
	"col-profile": "columnProfile",
	"col-state": "columnState",
	expand: "openFull",
	"grip-label": "grip",
	"deliver-title": "deliverSection",
	"deliver-sub": "toolsSub",
	"tools-label": "toolsPanel",
	inspect: "refresh",
	"installed-title": "panelProfiles",
	"detail-label": "lastReply",
	"recovery-title": "recoveryTitle",
	"recovery-sub": "recoverySub",
	select_auto: "goAutomatic",
	rollback: "rollBackLast",
	"recovery-label": "previousVersions",
	"open-copy": "openInEditor",
	"recovery-note": "previousHelp",
	"full-check": "check",
	"full-save": "save",
	"full-close": "closeFull"
}, Ae = 34, je = "panel_assistant.profiles.panels_open", Me = /* @__PURE__ */ new Set([
	"ambiguous",
	"refused",
	"rejected",
	"rolled_back",
	"unsupported",
	"error"
]), Ne = /* @__PURE__ */ new Set([
	"refused",
	"rejected",
	"rolled_back",
	"error"
]);
function Pe(e) {
	let t = (e?.profiles ?? []).filter((e) => e.active === !0 || e.selected === !0 || e.matches_this_device === !0), n = (e) => +(e.active === !0), r = /* @__PURE__ */ new Map();
	for (let e of t) {
		let t = `${e.origin}:${e.ref?.id}`, i = r.get(t);
		(!i || n(e) > n(i) || n(e) === n(i) && String(e.imported_at ?? "") > String(i.imported_at ?? "")) && r.set(t, e);
	}
	return [...r.values()].sort((e, t) => n(t) - n(e) || String(e.display_name ?? "").localeCompare(String(t.display_name ?? "")));
}
var Fe = /* @__PURE__ */ new Map([
	["product_version", "matchProductName"],
	["model", "matchModel"],
	["device", "matchDevice"]
]), Ie = /* @__PURE__ */ new Map([
	["equals", "matchEquals"],
	["starts_with", "matchStartsWith"],
	["contains", "matchContains"]
]);
function Le(e, t) {
	let n = e?.predicates;
	if (!Array.isArray(n) || !n.length) return "";
	let r = [];
	for (let e of n) {
		let n = Fe.get(e?.field), i = Ie.get(e?.op);
		if (!n || !i || typeof e.actual != "string" || typeof e.value != "string" || !e.actual.trim() || !e.value.trim()) return "";
		r.push(s(t.matchPredicate, {
			field: t[n],
			actual: e.actual,
			operator: t[i],
			value: e.value
		}));
	}
	return s(t.matchedOn, { predicates: r.join(" · ") });
}
var Re = (e) => JSON.stringify([e.id, e.revision]), ze = {
	select_auto: "selectAutoConfirm",
	rollback: "rollbackConfirm"
}, z = (e, t) => !!e && !!t && e.id === t.id && e.revision === t.revision, Be = (e) => JSON.stringify(e), Ve = (e) => {
	let t = e.result ?? {}, n = t.summary, r = [
		e.code,
		t.message,
		n?.display_name,
		n ? `Compatible: ${t.compatible ?? n.compatible}; matches this panel: ${n.matches_this_device}` : ""
	];
	for (let e of [...t.issues ?? [], ...n?.issues ?? []]) r.push(`${e.severity ?? ""} ${e.path ?? ""}: ${e.message ?? ""}`);
	return t.diff_from_active && r.push(JSON.stringify(t.diff_from_active, null, 2)), r.filter(Boolean).join("\n");
};
function He(e, t) {
	if (t.offset != null) {
		let e = Number(t.offset) || 0;
		return {
			from: e,
			to: Number(t.end_offset) || e
		};
	}
	let n = String(t.path ?? "").split(/[.[\]]+/).filter((e) => e && !/^\d+$/.test(e));
	if (!n.length) return null;
	let r = String(e).split("\n"), i = 0, a = -1;
	for (let e of n) {
		let t = RegExp(`^\\s*(?:-\\s+)?["']?${e.replace(/[^\w-]/g, "\\$&")}["']?\\s*:`), n = r.findIndex((e, n) => n >= i && t.test(e));
		if (n < 0) break;
		a = n, i = n + 1;
	}
	if (a < 0) return null;
	let o = r.slice(0, a).reduce((e, t) => e + t.length + 1, 0);
	return {
		from: o + r[a].search(/\S|$/),
		to: o + r[a].length
	};
}
var Ue = "schema: 2\nid: my-panel\nversion: 1.0.0\ndisplay_name: My panel\n# Paste or adapt a complete hardware profile here.\n", We = class {
	#e;
	#t;
	#n = !1;
	#r = !1;
	#i = [];
	#a = [];
	#o = 0;
	#s = "";
	#c = "";
	#l = !1;
	#u = !1;
	#d = null;
	#f = 0;
	#p = "";
	#m = !1;
	#h = "";
	#g = 0;
	#_ = !1;
	#v = "";
	#y = null;
	#b;
	#x = !1;
	#S = !1;
	#C = !1;
	#w = "";
	#T = null;
	#E = "";
	#D = null;
	#O = null;
	#k = 0;
	#A = [];
	#j = {};
	#M = [];
	#N = null;
	#P = "";
	#F = !1;
	#I = !1;
	#L = null;
	#R = "";
	#z = "";
	#B = !1;
	#V = "";
	#H = !1;
	#U = "";
	#W = 0;
	#G = 0;
	#K = 0;
	#q = /* @__PURE__ */ new Map();
	#J = 0;
	#Y = "";
	#X = "";
	#Z = {
		key: "",
		type: ""
	};
	#Q = null;
	#$ = 0;
	#ee = !1;
	#te = "";
	#ne = null;
	#re = 0;
	#ie = 0;
	#ae = /* @__PURE__ */ new Map();
	#oe = /* @__PURE__ */ new Map();
	#se = /* @__PURE__ */ new Map();
	#ce = /* @__PURE__ */ new Map();
	#le = /* @__PURE__ */ new Map();
	#ue = /* @__PURE__ */ new Map();
	#de = /* @__PURE__ */ new Map();
	#fe = /* @__PURE__ */ new Map();
	#pe(e) {
		let t = (this.#le.get(e) ?? 0) + 1;
		return this.#le.set(e, t), {
			entry: e,
			order: t,
			epoch: this.#fe.get(e) ?? 0,
			revision: this.#ae.get(e)
		};
	}
	#me(e, t) {
		if (e.order <= (this.#ue.get(e.entry) ?? 0)) return !1;
		this.#ue.set(e.entry, e.order);
		let n = `${e.epoch}:${e.revision}`;
		return t ? (this.#se.set(e.entry, {
			catalog: t,
			epoch: e.epoch,
			key: n,
			failed: !1
		}), this.#ce.delete(e.entry), this.#oe.set(e.entry, n)) : (this.#se.set(e.entry, {
			...this.#se.get(e.entry),
			failed: !0
		}), this.#ce.get(e.entry) === n ? this.#oe.set(e.entry, n) : this.#ce.set(e.entry, n)), !0;
	}
	#he(e) {
		return `${this.#fe.get(e) ?? 0}:${this.#ae.get(e)}`;
	}
	#ge(e) {
		return `${e}|${this.#he(e)}|${this.#de.get(e) === !0 ? "on" : "off"}`;
	}
	#_e(e, { rows: t = !1 } = {}) {
		let n = this.#se.get(e), r = !!n?.catalog && !n.failed && this.#de.get(e) === !0 && n.epoch === (this.#fe.get(e) ?? 0);
		return {
			catalog: n?.catalog,
			fresh: t ? r : r && n.key === this.#he(e)
		};
	}
	#ve = (e) => this.#e.querySelector(`#pr-${e}`);
	get #ye() {
		return o("profiles", this.#t.hass()?.language);
	}
	get #be() {
		let e = this.#t.hass()?.themes?.darkMode;
		return typeof e == "boolean" ? e ? "dark" : "light" : null;
	}
	constructor(e, t) {
		this.#e = e, this.#t = t, this.#b = fe(this.#ve("editor"), {
			textarea: this.#ve("yaml"),
			codeEditor: null,
			readOnly: !0,
			onChange: (e) => this.#Oe(e)
		}), this.#ve("library").addEventListener("change", () => {
			let e = this.#ve("library").value;
			this.#l ? (this.#p = this.#ye.keepDraft, this.render()) : this.#Je(e);
		});
		for (let e of ["target", "tools-target"]) this.#ve(e).addEventListener("change", () => this.#xe(this.#ve(e).value));
		let n = this.#ve("panels-section");
		try {
			let e = JSON.parse(localStorage.getItem(je));
			typeof e == "boolean" && (n.open = e);
		} catch {}
		n.addEventListener("toggle", () => {
			try {
				localStorage.setItem(je, JSON.stringify(n.open));
			} catch {}
		}), this.#ve("panels").addEventListener("change", (e) => {
			let t = e.target.closest?.("select[data-entry]");
			t && this.#$e("assign-panel", {
				entry: t.dataset.entry,
				key: t.value || null
			}).finally(() => this.render());
		}), this.#ve("panels").addEventListener("click", (e) => {
			let t = e.target.closest?.("button[data-entry]");
			t && this.#$e("reconcile", { entry: t.dataset.entry });
		}), this.#ve("installed").addEventListener("click", (e) => {
			let t = e.target.closest?.("button[data-ref]");
			if (!t) return;
			let n = JSON.parse(t.dataset.ref);
			if (this.#_e(this.#c).fresh) {
				if (t.dataset.action === "capture") this.#$e("capture", { ref: n });
				else {
					let e = t.dataset.origin === "bundled" ? "stock" : "custom", r = this.#i.find((t) => t.is_head !== !1 && t.source === e && z(t.ref, n))?.key;
					r && this.#$e("assign-panel", {
						entry: this.#c,
						key: r
					});
				}
			}
		}), this.#ve("new").addEventListener("click", () => {
			this.#l || this.#u || this.#d !== null || (this.#g++, this.#p = "", this.#m = !1, this.#s = "", this.#te = "", this.#ee = !0, this.#De(Ue, !0), this.#l = !0, this.#f++, this.#ke(), this.render());
		}), this.#ve("fork").addEventListener("click", () => {
			this.#u || this.#d !== null || (this.#ee = !0, this.#te = "", this.#x = !0, this.#b.setReadOnly(!1), this.#ke(), this.#l = !0, this.#f++, this.#p = this.#ye.forkHelp, this.render());
		}), this.#ve("discard").addEventListener("click", () => {
			this.#l = !1, this.#f++, this.#p = "", this.#m = !1, this.#ee = !1, this.#te = "", this.#De("", !1);
			let e = this.#i.find((e) => e.key === this.#s), t = (e) => e.profile_id ?? `${e.source}:${e.ref.id}`, n = (e?.source === "custom" && e.is_head === !1 ? this.#i.find((n) => n.source === "custom" && n.is_head !== !1 && t(n) === t(e)) : null)?.key ?? this.#s;
			this.#s = "", this.#i.some((e) => e.key === n) ? this.#Je(n) : (this.#s = "", this.render());
		});
		for (let e of ["validate", "full-check"]) this.#ve(e).addEventListener("click", () => this.#Me());
		this.#ve("full-save").addEventListener("click", () => this.#$e("save")), this.#ve("expand").addEventListener("click", () => this.#Ce(!0)), this.#ve("full-close").addEventListener("click", () => this.#Ce(!1)), this.#e.querySelector("#all-profiles").addEventListener("keydown", (e) => {
			e.key === "Escape" && !this.#ve("full").hidden && (e.preventDefault(), this.#Ce(!1));
		}), this.#we(), this.#ve("full").addEventListener("keydown", (e) => {
			if (e.key !== "Tab") return;
			let t = this.#e.querySelector("#pr-full-home .cm-content") ?? this.#ve("yaml"), n = [t?.isContentEditable || t?.tagName === "TEXTAREA" && !t.hidden && !t.readOnly ? t : null, ...[
				"full-check",
				"full-save",
				"full-close"
			].map((e) => this.#ve(e))].filter((e) => e && !e.disabled && !e.hidden), r = n.indexOf(this.#e.activeElement), i = e.shiftKey ? r <= 0 ? n.length - 1 : r - 1 : r < 0 || r === n.length - 1 ? 0 : r + 1;
			e.preventDefault(), n[i]?.focus();
		}), this.#ve("open-copy").addEventListener("click", () => this.#Te()), this.#ve("recovery").addEventListener("change", () => this.render()), this.#ve("type").addEventListener("change", () => {
			this.#Z = {
				key: this.#s,
				type: this.#ve("type").value
			}, this.render();
		}), this.#ve("assign-type").addEventListener("click", () => this.#$e(this.#dt() ? "clear-type" : "assign-type"));
		for (let e of [
			"save",
			"delete",
			"inspect",
			...Object.keys(ze)
		]) this.#ve(e).addEventListener("click", () => this.#$e(e));
		this.#ve("assign-panel").addEventListener("click", () => this.#$e("assign-panel", {
			entry: this.#c,
			key: this.#s,
			send: !0
		}));
	}
	#xe(e) {
		e !== this.#c && (this.#Se(e), this.render(), this.#Ge(e), this.#je(e), this.#Xe(e));
	}
	#Se(e) {
		this.#c = e, this.#h = "", this.#H = !1, this.#T = null, this.#E = "", this.#b?.setSchema?.([]), this.#N = null, this.#P = "", this.#L = null, this.#ie++, this.#Q = null, this.#$++, this.#k++, this.#D = null, this.#O = null, this.#V = "", this.#Ne(), this.#R &&= (this.#p = "", this.#m = !1, "");
	}
	#Ce(e) {
		let t = this.#ve("editor-frame");
		this.#ve("full").hidden = !e, (e ? this.#ve("full-home") : this.#ve("editor-home")).append(t), t.classList?.toggle("pr-editor-full", e), this.render(), setTimeout(() => {
			try {
				if (!e) {
					this.#ve("expand").focus();
					return;
				}
				this.#ke(), this.#ve("full").contains(this.#e.activeElement) || this.#ve("full-close").focus();
			} catch {}
		}, 0);
	}
	#we() {
		let e = this.#ve("grip"), t = this.#ve("editor-frame"), n = (e) => {
			t.style.height = `${Math.max(160, Math.round(e))}px`;
		}, r = 0, i = 0;
		e.addEventListener("pointerdown", (n) => {
			r = n.clientY, i = t.getBoundingClientRect().height, e.setPointerCapture?.(n.pointerId);
		}), e.addEventListener("pointermove", (t) => {
			e.hasPointerCapture?.(t.pointerId) && n(i + t.clientY - r);
		}), e.addEventListener("keydown", (e) => {
			let r = e.key === "ArrowDown" ? 40 : e.key === "ArrowUp" ? -40 : 0;
			r && (e.preventDefault(), n(t.getBoundingClientRect().height + r));
		});
	}
	async #Te() {
		let e = this.#ve("recovery").value;
		if (!e || this.#u) return;
		if (this.#l) {
			this.#p = this.#ye.keepDraft, this.#m = !0, this.render();
			return;
		}
		let t = this.#f;
		this.#u = !0, this.render();
		try {
			let n = await this.#Ie("recovery", { ref: JSON.parse(e) });
			if (t !== this.#f) {
				this.#p = this.#ye.keepDraft, this.#m = !0;
				return;
			}
			this.#g++, this.#s = "", this.#te = "", this.#ee = !0, this.#De(n.yaml, !0), this.#l = !0, this.#f++, this.#p = this.#ye.openedCopy, this.#m = !1, this.#ke();
		} catch (e) {
			this.#p = e.message || this.#ye.failed, this.#m = !0;
		} finally {
			this.#u = !1, this.render();
		}
	}
	show() {
		this.#n || (this.#n = !0, this.#Ee(), this.load()), this.render();
	}
	async #Ee() {
		if (this.#C) return;
		this.#C = !0;
		let e = await de();
		if (!e) {
			this.#C = !1;
			return;
		}
		let t = this.#ve("editor"), n;
		this.#S = !0;
		try {
			t.hidden = !1, n = e.create(t, {
				value: this.#b.getValue(),
				readOnly: !this.#x,
				theme: this.#be ?? void 0,
				invalidDiagnostic: this.#ye.invalidProfile,
				onChange: (e) => this.#Oe(e)
			});
		} catch {
			t.hidden = !0;
			return;
		} finally {
			this.#S = !1;
		}
		this.#ve("yaml").hidden = !0, this.#b = n, this.#w = this.#be ?? "", this.#T && n.setSchema(this.#T), this.#Ne();
	}
	#De(e, t, n = "") {
		this.#x = t, this.#z = n, this.#D = null, this.#O = null, this.#k++, this.#V && (this.#V = "", this.#R === this.#c && (this.#p = "", this.#m = !1, this.#R = "")), this.#S = !0;
		try {
			this.#b.setValue(e), this.#b.setReadOnly(!t);
		} finally {
			this.#S = !1;
		}
		this.#Ne();
	}
	#Oe() {
		this.#S || (this.#l = !0, this.#f++, this.#k++, this.#p = this.#ye.yamlChanged, this.#m = !1, this.#D = [{
			severity: "info",
			message: this.#ye.yamlChangedIssue
		}], this.#O = null, this.#Ne(), this.render());
	}
	#ke() {
		try {
			this.#b.focus();
		} catch {}
	}
	#Ae() {
		return this.#a.find((e) => e.entry_id === this.#c)?.online === !0;
	}
	async #je(e) {
		let t = this.#ge(e);
		if (e && t !== this.#E && this.#Ae()) {
			this.#E = t;
			try {
				let n = await this.#Ie("schema", { entry_id: e });
				if (e !== this.#c || t !== this.#ge(e) || !Array.isArray(n?.fields)) return;
				this.#T = n.fields, this.#X = t, this.#b.setSchema(n.fields);
			} catch {
				this.#E === t && (this.#E = "");
			}
		}
	}
	async #Me() {
		let e = this.#c, t = this.#b.getValue();
		if (this.#u || this.#d !== null || !t.trim() || !e) return;
		if (!this.#Ae()) {
			this.#p = this.#ye.validationNeedsPanel, this.#m = !0, this.render();
			return;
		}
		let n = ++this.#k;
		this.#u = !0, this.#p = this.#ye.validating, this.#R = e, this.#V = this.#ge(e), this.#m = !1, this.render();
		try {
			let r = await this.#Ie("validate", {
				entry_id: e,
				yaml: t
			});
			if (n !== this.#k || this.#V !== this.#ge(e)) return;
			if (r.outcome !== "applied") {
				this.#D = [{
					severity: "error",
					message: r.code || this.#ye.refused
				}], this.#O = null, this.#p = this.#ye.refused, this.#m = !0;
				return;
			}
			let i = r.result ?? {}, a = /* @__PURE__ */ new Set();
			this.#D = [...i.issues ?? [], ...i.summary?.issues ?? []].filter((e) => {
				let t = `${e.severity}|${e.path}|${e.message}`;
				return !a.has(t) && a.add(t);
			}), this.#O = Array.isArray(i.diff_from_active) ? i.diff_from_active : [], this.#m = i.compatible !== !0, this.#p = this.#m ? this.#ye.incompatible : this.#ye.valid;
		} catch (e) {
			if (n !== this.#k) return;
			this.#D = [{
				severity: "error",
				message: e.message || this.#ye.failed
			}], this.#O = null, this.#p = e.message || this.#ye.failed, this.#m = !0;
		} finally {
			this.#u = !1, this.#Ne(), this.render();
		}
	}
	#Ne() {
		let e = this.#ye, t = this.#ve("issues");
		t.replaceChildren();
		let n = this.#b.getValue(), r = [];
		if (!this.#D?.length) {
			let n = document.createElement("p");
			n.className = "profile-empty", n.textContent = this.#D ? e.noIssues : e.notValidated, t.append(n);
		}
		for (let i of this.#D ?? []) {
			let a = String(i.severity ?? "error").toLowerCase(), o = [
				"info",
				"warning",
				"error"
			].includes(a) ? a : "error", c = document.createElement("div");
			c.className = `profile-issue ${o}`;
			let l = [];
			i.path && l.push(String(i.path)), i.line && l.push(i.column ? s(e.lineColumn, {
				line: i.line,
				column: i.column
			}) : `line ${i.line}`);
			let u = document.createElement("span");
			u.className = "profile-issue-loc", u.textContent = l.join(" · ") || o;
			let d = document.createElement("span");
			d.textContent = String(i.message || i.code || e.invalidProfile), c.append(u, d), t.append(c);
			let f = i.path || i.offset != null ? He(n, i) : null;
			f && r.push({
				...f,
				severity: o,
				message: d.textContent
			});
		}
		this.#b.setDiagnostics(r), this.#Pe();
	}
	#Pe() {
		let e = this.#ye, t = this.#ve("diff");
		if (t.replaceChildren(), !this.#O) return;
		if (!this.#O.length) {
			let n = document.createElement("p");
			n.className = "profile-empty", n.textContent = this.#O ? e.compareNoChanges : e.comparePending, t.append(n);
			return;
		}
		let n = (t) => t == null ? e.compareUnset : String(t);
		for (let e of this.#O) {
			let r = document.createElement("div");
			r.className = "profile-diff-row";
			let i = document.createElement("div");
			i.className = "profile-diff-path", i.textContent = String(e.path ?? "");
			let a = document.createElement("div");
			a.className = "profile-diff-value", a.textContent = `${n(e.before)} → ${n(e.after)}`, r.append(i, a), t.append(r);
		}
	}
	hide() {
		this.#n = !1, this.#re++, this.#ie++, this.#Q = null, this.#$++, this.render();
	}
	panels(e) {
		this.#ae = new Map(e.map((e) => [e.entry_id, e.catalog])), this.#K++;
		for (let t of e) t.state !== "reachable" && this.#q.set(t.entry_id, this.#K);
		for (let t of e) if (t.state !== "reachable") {
			this.#de.set(t.entry_id, !1);
			let e = this.#a.find((e) => e.entry_id === t.entry_id);
			e && (e.online = !1);
		}
		this.#n && this.#r && (this.render(), this.#Fe(!1));
	}
	changed() {
		this.#n && this.#r && this.#Fe(!0);
	}
	async #Fe(e) {
		let t = this.#re, n = ++this.#W, r = this.#K, i;
		try {
			i = await this.#Ie("list");
		} catch {
			return;
		}
		if (t !== this.#re || n <= this.#G || !this.#n) return;
		this.#G = n, this.#Le(i, r);
		let a = this.#c;
		this.#a.some((e) => e.entry_id === this.#c) || this.#Se(this.#a[0]?.entry_id ?? "");
		let o = a !== this.#c, s = new Set(this.#a.filter((e) => e.online && this.#oe.get(e.entry_id) !== this.#he(e.entry_id)).map((e) => e.entry_id));
		this.render(), o && !s.has(this.#c) && this.#Xe(this.#c), await Promise.all([
			s.size ? this.#ze(t, s) : null,
			e || o || s.has(this.#c) || !this.#Ae() ? this.#Ge(this.#c) : null,
			this.#je(this.#c)
		]);
	}
	async #Ie(e, t = {}) {
		return this.#t.hass().callWS({
			type: "panel_assistant/profiles",
			action: e,
			...t
		});
	}
	async load() {
		if (!this.#n) return;
		let e = ++this.#re, t = ++this.#W, n = this.#K;
		try {
			let r = await this.#Ie("list");
			if (e !== this.#re || t <= this.#G || !this.#n || (this.#G = t, this.#Le(r, n), this.#a.some((e) => e.entry_id === this.#c) || this.#Se(this.#a[0]?.entry_id ?? ""), this.render(), n !== this.#K && this.#Fe(!1), await Promise.all([
				this.#ze(e),
				this.#Ge(this.#c),
				this.#je(this.#c)
			]), e !== this.#re || !this.#n)) return;
			let i = this.#We()[0];
			!this.#l && !this.#u && !this.#s && this.#d === null && i && await this.#Je(i.key);
		} catch (t) {
			if (e !== this.#re) return;
			this.#p = t.message || this.#ye.failed, this.#m = !0;
		}
		this.render();
	}
	#Le(e, t = this.#K) {
		t >= this.#J && (this.#J = t, this.#Re(e.panels ?? [], t)), !(Number.isInteger(e.generation) && e.generation < this.#o) && (this.#i = e.profiles ?? [], this.#o = e.generation, this.#r = !0, this.#_ = e.writable !== !1, this.#v = e.storage_status ?? "", this.#y = e.stored_yaml_bytes ?? null, this.#s && !this.#l && !this.#i.some((e) => e.key === this.#s) && (this.#s = "", this.#te = "", this.#ee = !1, this.#De("", !1)), this.#te && !this.#l && this.#i.find((e) => e.key === this.#te)?.is_head === !1 && (this.#te = "", this.#B = !1, this.#De(this.#b.getValue(), !1, this.#z)), this.#A = e.assignments ?? [], this.#j = e.migrations ?? {}, this.#M = e.recovery ?? [], this.#ne = e.discovery ?? null);
	}
	#Re(e, t) {
		this.#a = e;
		for (let e of this.#a) {
			let n = e.online === !0 && !((this.#q.get(e.entry_id) ?? 0) > t);
			e.online = n, n && this.#de.get(e.entry_id) !== !0 && this.#fe.set(e.entry_id, (this.#fe.get(e.entry_id) ?? 0) + 1), this.#de.set(e.entry_id, n);
		}
	}
	async #ze(e, t = null) {
		let n = this.#a.filter((e) => e.online && (!t || t.has(e.entry_id))).map((e) => this.#pe(e.entry_id));
		this.#F = n.length > 0 && !this.#I, this.#F && this.render(), await Promise.all(Array.from({ length: Math.min(3, n.length) }, async () => {
			for (; n.length && e === this.#re && this.#n;) {
				let t = n.shift(), r = null;
				try {
					r = await this.#Ye(t);
				} catch {}
				if (e !== this.#re || !this.#n) return;
				this.#me(t, r);
			}
		})), e === this.#re && this.#n && (this.#F = !1, this.#I = !0, this.render());
	}
	#Be(e) {
		let t = this.#i.filter((t) => z(t.ref, e?.ref)), n = e?.origin === "bundled" ? "stock" : e?.origin === "imported" ? "custom" : null, r = t.filter((e) => e.source === n), i = r.length ? r : t;
		return i.find((e) => e.is_head !== !1) ?? i[0];
	}
	#Ve(e, t) {
		return !!e && !!t && (e.key === t.key || !!e.profile_id && e.profile_id === t.profile_id && (e.source === "custom" && t.source === "custom" || e.is_head === !1 || t.is_head === !1));
	}
	#He(e) {
		return this.#a.flatMap((t) => {
			let n = this.#_e(t.entry_id, { rows: !0 });
			if (!n.fresh) return [];
			let r = n?.catalog?.active, i = this.#Be(r);
			return this.#Ve(e, i) ? [{
				panel: t,
				observation: n,
				active: r,
				member: i
			}] : [];
		});
	}
	#Ue(e) {
		let t = (e) => this.#i.find((t) => t.key === e);
		return [...this.#A.filter((n) => n.scope === "panel" && this.#Ve(e, t(n.key))), ...this.#a.filter((n) => n.default?.state === "assigned" && !this.#A.some((e) => e.scope === "panel" && e.target === n.entry_id) && this.#Ve(e, t(n.default.key)))];
	}
	#We() {
		let e = this.#i.filter((e) => e.is_head !== !1), t = (e) => {
			let t = this.#He(e);
			return [
				t.filter((e) => e.observation.fresh).length,
				Number(e.follower_count ?? 0) + this.#Ue(e).length,
				t.length
			];
		};
		return e.map((e) => ({
			profile: e,
			score: t(e)
		})).filter((e) => e.score.some(Boolean)).sort((e, t) => t.score[0] - e.score[0] || t.score[1] - e.score[1] || t.score[2] - e.score[2] || e.profile.display_name.localeCompare(t.profile.display_name)).map((e) => e.profile);
	}
	async #Ge(e) {
		if (!e || e !== this.#c) return;
		let t = ++this.#ie;
		if (!this.#a.find((t) => t.entry_id === e)?.online) {
			this.#N = null, this.#P = this.#ye.offlineDesired, this.render();
			return;
		}
		let n = this.#pe(e), r = this.#ge(e);
		try {
			let i = await this.#Ie("desired", { entry_id: e });
			if (e !== this.#c || t !== this.#ie || r !== this.#ge(e) || i.generation < this.#o) return;
			this.#N = {
				...i,
				readKey: `${n.epoch}:${n.revision}`
			}, this.#P = "", i.catalog && this.#me(n, i.catalog);
		} catch (n) {
			e === this.#c && t === this.#ie && (this.#N = null, this.#P = n.message || this.#ye.failed);
		}
		this.render();
		try {
			let n = await this.#Ie("report", { entry_id: e });
			e === this.#c && t === this.#ie && r === this.#ge(e) && (this.#L = n?.facts ?? null, this.#U = r, this.render());
		} catch {
			e === this.#c && t === this.#ie && (this.#L = null, this.render());
		}
	}
	#Ke(e, t) {
		if (e.is_head === !1) return !1;
		let n = this.#i.find((t) => t.key === e.key);
		return n ? n.is_head !== !1 : Number.isInteger(t) && t > this.#o;
	}
	#qe(e) {
		return !!e && this.#i.some((t) => t.key === e) && this.#z === e && this.#B;
	}
	async #Je(e) {
		if (!e) {
			this.render();
			return;
		}
		let t = ++this.#g, n = this.#f;
		this.#d = e, this.render();
		try {
			let r = await this.#Ie("get", { key: e });
			if (t !== this.#g || n !== this.#f) return;
			let i = this.#i.find((t) => t.key === e), a = !this.#r || this.#Ke(r.profile, r.generation);
			if (this.#r && !i && !a) {
				this.#p = this.#ye.failed, this.#m = !0;
				return;
			}
			this.#B = a, this.#s = e, this.#ee = !1, this.#te = r.profile.source === "custom" && a ? e : "", this.#De(r.profile.yaml, r.profile.source !== "stock" && a, e), this.#l = !1, this.#p = "", this.#m = !1;
		} catch (e) {
			t === this.#g && (this.#p = e.message || this.#ye.failed, this.#m = !0);
		} finally {
			t === this.#g && (this.#d = null), this.render();
		}
	}
	async #Ye(e) {
		let t = e.entry, n = t === this.#c && this.#Ae() && this.#he(t) === `${e.epoch}:${e.revision}`, r = this.#ge(t), i = this.#re, a = n ? ++this.#$ : 0, o = null;
		try {
			return o = (await this.#Ie("panel", {
				entry_id: t,
				...n ? { include_matched_rule: !0 } : {}
			})).catalog ?? null, o;
		} finally {
			if (n && this.#n && i === this.#re && a === this.#$ && r === this.#ge(this.#c)) {
				let e = new Map((o?.profiles ?? []).filter((e) => e.origin === "bundled" && e.ref && e.matched_rule).map((e) => [Re(e.ref), e.matched_rule]));
				this.#Q = {
					at: r,
					revision: o?.catalog_revision,
					rules: e
				};
			}
		}
	}
	async #Xe(e) {
		if (this.#n && this.#Ae()) {
			try {
				await this.#Ye(this.#pe(e));
			} catch {}
			this.render();
		}
	}
	async #Ze(e) {
		let t = this.#re, n = this.#pe(e), r;
		try {
			r = await this.#Ye(n);
		} catch (r) {
			throw e === this.#c && t === this.#re && this.#n && this.#me(n, null), r;
		}
		return e !== this.#c || t !== this.#re || !this.#n ? !1 : (this.#me(n, r), this.#H = !0, !0);
	}
	#Qe() {
		let e = this.#_e(this.#c).fresh ? this.#et : null;
		if (!e) return "";
		let t = `${this.#ye.selection}: ${JSON.stringify(e.selection ?? null)}\n${this.#ye.activationState}: ${e.activation?.state ?? "—"}\n${e.activation?.state === "active" ? this.#ye.active : this.#ye.reportedProfile}: ${e.active?.display_name ?? "—"}${e.active?.ref ? ` (${e.active.ref.id} @ ${e.active.ref.revision})` : ""}`;
		return e.activation?.message && (t += `\n${e.activation.message}`), t;
	}
	async #$e(e, t = {}) {
		if (this.#u || this.#d !== null) return;
		let n = this.#s, r = this.#c, i = this.#f, a = this.#K, o = this.#i.find((e) => e.key === n);
		if ([
			"save",
			"delete",
			"capture",
			"assign-type",
			"clear-type",
			"assign-panel",
			"reconcile"
		].includes(e) && !this.#_ || e === "assign-type" && (!o || this.#l || o.is_head === !1) || ["assign-type", "clear-type"].includes(e) && (!this.#ut() || this.#ee || !this.#qe(n)) || e === "assign-panel" && (!t.entry || t.send && (!this.#qe(n) || this.#l || o?.is_head === !1)) || ["inspect", "capture"].includes(e) && !r || e === "reconcile" && !t.entry) return;
		let c;
		if (Object.hasOwn(ze, e)) {
			if (!this.#tt(e)) return;
			let t = s(this.#ye[ze[e]], { panel: this.#nt(r) }), n = e === "select_auto" || this.#et.rollback_auto === !0;
			if (c = {
				entry_id: r,
				expected_generation: this.#o,
				expected_catalog_revision: this.#et.catalog_revision,
				confirm: !0
			}, n && this.#N.recovery.automatic_uncertain === !0 && (t += `\n\n${this.#ye.automaticRecoveryUncertain}`, c.acknowledge_automatic_uncertainty = !0), !window.confirm(t)) return;
		}
		if (e === "save" && !this.#l || e === "delete" && (this.#l || o?.can_delete !== !0 || !window.confirm(s(this.#ye.deleteConfirm, { profile: o.display_name })))) return;
		let l = [
			"inspect",
			"reconcile",
			"assign-panel",
			...Object.keys(ze)
		].includes(e), u = ["reconcile", "assign-panel"].includes(e) ? t.entry : r, d = () => !l || u === this.#c;
		this.#u = !0, d() && (this.#p = this.#ye.working, this.#m = !1), this.#R = l ? u : "", this.#Y = l ? this.#ge(u) : "", this.render();
		try {
			let o;
			if (e === "inspect") {
				let e = await this.#Ze(r);
				await this.#Ge(r), d() && (this.#p = e ? this.#ye.refreshed : "");
			} else if (e === "delete") o = await this.#Ie("delete", {
				key: n,
				expected_generation: this.#o
			}), this.#s = "", this.#ee = !1, this.#l || (this.#te = "", this.#De("", !1)), this.#Le(o, a), this.#p = this.#l ? this.#ye.unsaved : this.#ye.deleted;
			else if ([
				"assign-type",
				"clear-type",
				"assign-panel"
			].includes(e)) {
				let i = e === "assign-panel" ? "panel" : "type", s = i === "panel" ? t.key : e === "clear-type" ? null : n;
				o = await this.#Ie("assign", {
					scope: i,
					target: i === "type" ? this.#ut() : t.entry,
					key: s,
					expected_generation: this.#o
				}), this.#Le(o, a), await this.#Ge(r), d() && (this.#p = this.#ye.assignmentSaved);
			} else if (e === "reconcile") {
				o = await this.#Ie("reconcile", {
					entry_ids: [t.entry],
					expected_generation: this.#o
				});
				let e = o.results ?? [];
				if (d()) {
					this.#H = !1, this.#h = e.map((e) => `${this.#nt(e.entry_id)}: ${this.#rt(e.state)}${e.ref ? ` · ${e.ref.id} @ ${e.ref.revision}` : ""}${e.reason ? ` · ${e.reason}` : ""}${e.assignment_changed ? ` · ${this.#ye.assignmentChanged}` : ""}`).join("\n") + `\n\n${JSON.stringify(e, null, 2)}`;
					let t = e.some((e) => e.assignment_changed || e.reason === "assignment_changed");
					this.#m = e.some((e) => e.state !== "delivered") || t, this.#p = t ? this.#ye.assignmentChanged : this.#ye.reconcileResult;
				}
				await this.load();
			} else if (e === "save" || e === "capture") {
				let n = e === "save" && !!this.#te, a = e === "save" && this.#ee, s = this.#o, c = e === "save" ? {
					yaml: this.#b.getValue(),
					...n ? { edit_key: this.#te } : {}
				} : {
					entry_id: r,
					ref: t.ref
				};
				if (o = await this.#Ie(e, {
					...c,
					expected_generation: s
				}), a && o.generation === s) {
					this.#p = this.#ye.copyNeedsChange, this.#m = !0;
					return;
				}
				let l = o.profile.source === "custom" && this.#Ke(o.profile, o.generation);
				this.#g++, this.#d = null, o.generation > this.#o && (this.#o = o.generation);
				let u = e === "save" && i !== this.#f;
				(e === "save" || i === this.#f) && (this.#s = o.profile.key, this.#ee = !1, this.#te = l || u ? o.profile.key : "", this.#B = l), i === this.#f ? (this.#De(o.profile.yaml, l, o.profile.key), this.#l = !1) : e === "save" && (this.#z = o.profile.key), this.#p = i === this.#f ? l ? n ? this.#ye.savedFollowing : this.#ye.saved : this.#ye.revisionHistory : this.#ye.unsaved, await this.load();
			} else if (c) {
				o = await this.#Ie(e, c);
				let t = o.outcome === "applied" && o.result?.ok === !0;
				this.#m = !t, this.#p = t ? this.#ye.activationRequested : this.#ye.refused, this.#h = Ve(o), this.#H = !1, d() || (this.#p = "", this.#m = !1, this.#h = ""), await this.#Ge(r);
			}
		} catch (t) {
			let n = t.code === "profile_conflict" || t.error?.code === "profile_conflict";
			if (!d()) this.#p = "", this.#m = !1, n && await this.load();
			else {
				n ? (await this.load(), this.#p = this.#ye.conflict) : this.#p = t.message || this.#ye.failed, this.#m = !0;
				let r = this.#i.find((e) => e.key === this.#te);
				e === "save" && this.#te && (!r || r.is_head === !1) && (this.#p = this.#ye.sharedReplaced);
			}
		} finally {
			d() || (this.#p = "", this.#m = !1, this.#h = ""), this.#u = !1, this.render();
		}
	}
	get #et() {
		return this.#_e(this.#c).catalog ?? null;
	}
	#tt(e) {
		let t = this.#_e(this.#c), n = t.catalog?.catalog_revision;
		return this.#Ae() && t.fresh && Number.isInteger(n) && this.#N?.catalog?.catalog_revision === n && this.#N.readKey === this.#he(this.#c) && this.#N.generation === this.#o && this.#N.recovery?.[e] === !0;
	}
	#nt(e) {
		return this.#a.find((t) => t.entry_id === e)?.title ?? e;
	}
	#rt(e) {
		return this.#ye[{
			assigned: "stateAssigned",
			unassigned: "stateUnassigned",
			ambiguous: "stateAmbiguous",
			pending: "statePending",
			delivered: "stateDelivered",
			refused: "stateRefused",
			offline: "stateOffline",
			applying: "stateApplying",
			applied: "stateApplied",
			current: "stateCurrent",
			rejected: "stateRejected",
			rolled_back: "stateRolledBack",
			unsupported: "stateUnsupported",
			error: "stateError",
			unknown: "stateUnknown"
		}[e]] ?? e ?? "—";
	}
	get #it() {
		return this.#N && this.#Ae() && this.#N.readKey === this.#he(this.#c) ? this.#N : null;
	}
	#at(e) {
		let t = this.#it?.convergence, n = (e.entry_id === this.#c && t && (!e.convergence || z(t.desired_ref, e.convergence.desired_ref)) ? t : e.convergence) ?? {}, r = this.#_e(e.entry_id, { rows: !0 }), i = !!n.desired_ref && !["unassigned", "ambiguous"].includes(n.state), a = n.state === "applied" && !z(n.desired_ref, n.applied_ref) ? "pending" : n.state;
		if (["current", "applied"].includes(a) && r?.fresh) {
			let e = r.catalog?.active, t = r.catalog?.activation?.state;
			e ? z(n.desired_ref, e.ref) ? t !== "active" && (a = [
				"pending",
				"applying",
				"rejected",
				"rolled_back"
			].includes(t) ? t : "unknown") : a = "pending" : a = "unknown";
		}
		!["current", "applied"].includes(a) || e.online && r?.fresh || (a = e.online ? "unknown" : "offline"), n.error && ["current", "applied"].includes(a) && (a = "error");
		let o = i && ["current", "applied"].includes(a) && r?.fresh && r.catalog?.activation?.state === "active" && z(n.desired_ref, r.catalog?.active?.ref) && !n.error;
		return {
			status: n,
			state: a ?? "unknown",
			enrolled: i,
			observation: r,
			healthy: !!o
		};
	}
	#ot() {
		let e = this.#i.find((e) => e.key === this.#s);
		return e?.source === "stock" && this.#i.some((t) => t.source === "stock" && t.ref.id === e.ref.id) ? e.ref.id : "";
	}
	#st() {
		return this.#Z.key === this.#s ? this.#Z.type : "";
	}
	#ct() {
		let e = this.#i.find((e) => e.key === this.#s);
		return e ? this.#A.filter((t) => t.scope === "type" && this.#Ve(e, this.#i.find((e) => e.key === t.key))).map((e) => e.target) : [];
	}
	#lt() {
		let e = this.#ot();
		return !!this.#s && (!e || this.#ct().some((t) => t !== e));
	}
	#ut() {
		return (this.#lt() ? this.#st() : "") || this.#ot();
	}
	#dt() {
		let e = this.#ut(), t = this.#i.find((e) => e.key === this.#s);
		return !!e && !!t && this.#A.some((n) => n.scope === "type" && n.target === e && this.#Ve(t, this.#i.find((e) => e.key === n.key)));
	}
	#ft(e) {
		return this.#i.find((t) => t.source === "stock" && t.ref.id === e && t.is_head !== !1)?.display_name ?? e;
	}
	#pt(e, t, n) {
		let r = JSON.stringify(t);
		if (e.dataset.options !== r) {
			e.dataset.options = r, e.replaceChildren();
			for (let n of t) {
				if (!n.rows.length) continue;
				let t = n.label ? document.createElement("optgroup") : e;
				n.label && (t.label = n.label, e.append(t));
				for (let [e, r] of n.rows) {
					let n = document.createElement("option");
					n.value = e, n.textContent = r, t.append(n);
				}
			}
		}
		e.value !== n && (e.value = n);
	}
	#mt(e) {
		return e?.profiles?.find((e) => e.origin === "bundled" && e.matches_this_device === !0)?.display_name ?? "";
	}
	#ht(e) {
		let t = this.#ye, { status: n, state: r, enrolled: i, observation: a, healthy: o } = this.#at(e), c = a?.catalog, l = this.#A.find((t) => t.scope === "panel" && t.target === e.entry_id), u = e.default?.state === "assigned" ? e.default : null, d = u ? this.#i.find((e) => e.key === u.key) : null, f = d && u.scope === "type" ? s(t.everyType, {
			profile: d.display_name,
			type: this.#ft(u.target)
		}) : d ? s(t.automaticNamed, { profile: d.display_name }) : t.automatic, p = new Set((c?.profiles ?? []).filter((e) => e.matches_this_device === !0).map((e) => e.ref.id)), m = this.#i.filter((e) => e.is_head !== !1 && (e.source === "custom" || p.has(e.ref.id) || e.key === l?.key)), h = !e.online, g = h ? "wait" : o ? "ok" : Me.has(r) ? "bad" : i ? "wait" : "", _ = h ? t.offlineShort : o ? t.stateUpToDate : Me.has(r) ? this.#rt(r) : !i && a?.fresh && c?.active ? t.stateRunning : this.#rt(r), v = c?.active, y = !o && v ? s(a?.fresh && !h ? t.runsProfile : t.lastRanProfile, { profile: `${v.display_name ?? v.ref.id} · ${String(v.ref.revision).slice(0, 8)}` }) : "", b = [
			h ? t.updatesOnReconnect : Ne.has(r) ? t.keptLastWorking : "",
			o ? "" : n.error,
			y
		].filter(Boolean).join(" · ");
		return {
			entry: e.entry_id,
			title: e.title,
			hardware: this.#mt(c),
			automatic: f,
			value: l?.key ?? "",
			choices: m.map((e) => [e.key, `${e.display_name}${e.source === "stock" ? ` · ${t.stock}` : ""}`]),
			tone: g,
			chip: _,
			note: b,
			again: Ne.has(r) && !h && (Ne.has(n.state) || this.#_e(e.entry_id).fresh)
		};
	}
	#gt(e) {
		let t = this.#ye, n = this.#a.map((e) => this.#ht(e)), r = F(this.#ve("panels"), n, (e) => e.entry, (e) => JSON.stringify(e), (e) => {
			let n = document.createElement("div");
			n.className = "frow pr-prow";
			let r = document.createElement("span");
			if (r.className = "pr-pname", r.textContent = e.title, e.hardware) {
				let t = document.createElement("small");
				t.textContent = e.hardware, r.append(t);
			}
			let i = document.createElement("span");
			i.className = "pr-pchoice";
			let a = document.createElement("select");
			a.dataset.entry = e.entry, a.setAttribute("aria-label", s(t.profileFor, { panel: e.title })), i.append(a);
			let o = document.createElement("span");
			if (o.className = "pr-pstate", e.again) {
				let r = document.createElement("button");
				r.type = "button", r.className = "pbtn", r.dataset.entry = e.entry, r.textContent = t.sendAgain, o.append(r), n.again = r;
			}
			let c = document.createElement("span"), l = document.createElement("span");
			if (l.className = `pr-chip${e.tone ? ` ${e.tone}` : ""}`, l.textContent = e.chip, c.append(l), e.note) {
				let t = document.createElement("small");
				t.textContent = e.note, c.append(t);
			}
			return o.append(c), n.append(r, i, o), n.menu = a, n;
		});
		for (let [t, i] of n.entries()) {
			let n = r[t].menu;
			this.#pt(n, [{ rows: [["", i.automatic], ...i.choices] }], i.value), P(n, e || !this.#_), r[t].again && P(r[t].again, e || !this.#_);
		}
		let i = n.filter((e) => e.tone === "bad").length, a = this.#a.filter((e) => !e.online).length;
		j(this.#ve("panels-count"), s(t.panelsCount, { count: n.length })), j(this.#ve("panels-attention"), [i ? s(t.panelsAttention, { count: i }) : "", a ? s(t.panelsOffline, { count: a }) : ""].filter(Boolean).map((e) => ` · ${e}`).join(""));
		let o = this.#ne && (this.#ne.state === "error" || this.#ne.errors?.length);
		j(this.#ve("discovery"), o ? `${t.discoveryFailed}${this.#ne.errors?.length ? `\n${this.#ne.errors.map((e) => typeof e == "string" ? e : JSON.stringify(e)).join("\n")}` : ""}` : ""), N(this.#ve("discovery"), !o);
	}
	#_t(e) {
		let t = this.#ye, n = this.#a.find((e) => e.entry_id === this.#c), r = this.#_e(this.#c), i = r.catalog, a = !!n?.online && r.fresh, o = Pe(i), c = i?.selection?.mode === "pinned", l = this.#Q, u = a && l?.at === this.#ge(this.#c) && Number.isInteger(l.revision) && l.revision === i.catalog_revision ? l.rules : null, d = n ? o.map((e) => {
			let n = this.#i.some((t) => z(t.ref, e.ref)), r = this.#i.find((t) => t.is_head !== !1 && t.source === (e.origin === "bundled" ? "stock" : "custom") && z(t.ref, e.ref));
			return {
				ref: e.ref,
				name: e.display_name ?? e.ref.id,
				running: e.active === !0,
				switching: e.selected === !0 && e.active !== !0,
				fresh: a,
				origin: e.origin === "bundled" ? t.stock : t.custom,
				bundled: e.origin === "bundled",
				matchedRule: Le(e.origin === "bundled" ? u?.get(Re(e.ref)) : null, t),
				why: e.active === !0 ? c ? t.rowPinned : t.rowAuto : e.selected === !0 ? t.rowSelected : t.rowMatches,
				capture: e.origin !== "bundled" && !n,
				use: e.active !== !0 && e.selected !== !0 && !!r
			};
		}) : [], f = n ? n.online ? i ? t.installedNone : s(t.installedReading, { panel: n.title }) : s(t.installedOffline, { panel: n.title }) : t.choosePanel, p = F(this.#ve("installed"), d.length ? d : [{ empty: f }], (e) => e.empty ?? Be(e.ref), (e) => JSON.stringify(e), (e) => this.#vt(e));
		for (let t of p.map((e) => e.button).filter(Boolean)) P(t, e || !this.#_ || !a || this.#l && t.dataset.action === "capture");
		let m = this.#U === this.#ge(this.#c) ? this.#L : null, h = m && (m.product_version || m.model || m.device) ? s(t.panelFacts, {
			product: m.product_version ?? "—",
			model: m.model ?? "—",
			device: m.device ?? "—"
		}) : "";
		j(this.#ve("facts"), h), N(this.#ve("facts"), !h);
	}
	#vt(e) {
		let t = this.#ye;
		if (e.empty) {
			let t = document.createElement("p");
			return t.className = "profile-empty", t.textContent = e.empty, t;
		}
		let n = document.createElement("div");
		n.className = "pr-irow";
		let r = document.createElement("span");
		if (r.className = "pr-iname", r.textContent = e.name, e.running || e.switching) {
			let n = document.createElement("span");
			n.className = "pr-chip run", n.textContent = e.fresh ? e.running ? t.chipRunning : t.chipSwitching : e.running ? t.chipLastRunning : t.chipLastSwitching, r.append(" ", n);
		}
		let i = document.createElement("small");
		if (i.textContent = `${e.origin} · ${e.why}`, n.append(r, i), e.matchedRule) {
			let t = document.createElement("small");
			t.textContent = e.matchedRule, n.append(t);
		}
		if (e.capture || e.use) {
			let r = document.createElement("button");
			r.type = "button", r.className = "pbtn", r.dataset.ref = JSON.stringify(e.ref), r.dataset.origin = e.bundled ? "bundled" : "imported", r.dataset.action = e.capture ? "capture" : "use", r.textContent = e.capture ? t.copyToLibrary : t.useThis, n.append(r), n.button = r;
		}
		return n;
	}
	#yt() {
		this.#R && this.#R === this.#c && this.#Y && this.#Y !== this.#ge(this.#c) && !this.#u && (this.#p = "", this.#m = !1, this.#h = "", this.#R = "", this.#Y = ""), this.#V && this.#V !== this.#ge(this.#c) && (this.#V = "", this.#k++, this.#D = null, this.#O = null, this.#Ne(), this.#R === this.#c && (this.#p = "", this.#m = !1, this.#R = ""));
	}
	render() {
		this.#yt(), this.#T && this.#X !== this.#ge(this.#c) && (this.#T = null, this.#X = "", this.#b?.setSchema?.([]));
		let e = this.#be ?? "";
		e !== this.#w && (this.#w = e, this.#b.setTheme?.(e || null));
		let t = this.#ye;
		N(this.#e.querySelector("#all-profiles"), !this.#n);
		for (let [e, n] of Object.entries(ke)) j(this.#ve(e), t[n]);
		let n = this.#u || this.#d !== null, r = this.#r ? this.#v === "unreadable" ? t.storageUnreadable : this.#_ ? "" : t.storageReadOnly : "";
		j(this.#ve("storage"), r), N(this.#ve("storage"), !r), this.#gt(n);
		let i = this.#i.find((e) => e.key === this.#s), a = this.#We(), o = (e) => `${e.display_name} · ${e.source === "stock" ? t.stock : t.custom}`, c = (e) => e.profile_id ?? `${e.source}:${e.ref.id}`, l = i ? this.#i.filter((e) => e.is_head === !1 && c(e) === c(i)) : [], u = this.#i.filter((e) => e.is_head !== !1 && !a.includes(e)), d = i?.is_head === !1 ? this.#i.find((e) => e.is_head !== !1 && c(e) === c(i)) : i;
		this.#pt(this.#ve("library"), [
			{ rows: [["", t.chooseProfile]] },
			{
				label: t.groupUsed,
				rows: a.map((e) => [e.key, o(e)])
			},
			{
				label: d ? s(t.groupEarlier, { profile: d.display_name }) : "",
				rows: l.map((e) => [e.key, s(t.readOnlyVersion, { label: [e.content_version, e.ref.revision.slice(0, 8)].filter(Boolean).join(" · ") })])
			},
			{
				label: t.groupCustom,
				rows: u.filter((e) => e.source === "custom").map((e) => [e.key, o(e)])
			},
			{
				label: t.groupSupplied,
				rows: u.filter((e) => e.source === "stock").map((e) => [e.key, e.display_name])
			}
		], this.#d ?? this.#s);
		let f = i ? this.#a.filter((e) => this.#He(i).some((t) => t.panel.entry_id === e.entry_id)).map((e) => e.title) : [], p = !!this.#te, m = this.#ee ? i ? t.copyHelp : t.saveNew : i?.is_head === !1 && !p ? t.revisionHistory : this.#l ? t.unsaved : i?.source === "stock" ? t.stockHelp : i ? t.customHelp : "";
		j(this.#ve("source"), [f.length ? s(t.usedBy, { panels: f.join(", ") }) : "", m].filter(Boolean).join(" "));
		let h = this.#b.getValue().split("\n").length;
		j(this.#ve("yaml-label"), s(t.yamlLines, { count: h })), N(this.#ve("library-size"), this.#y === null), this.#y !== null && j(this.#ve("library-size"), s(t.librarySize, { size: xe(this.#y, this.#t.hass()?.language) }));
		let g = this.#ve("editor-frame");
		g.style && !g.style.height && !g.classList?.contains("pr-editor-full") && (g.style.height = `calc(${Ae} * 1.45 * 13px + 8px)`), j(this.#ve("full-title"), this.#ee ? `${i?.display_name ?? t.editSection} · ${i ? t.copyHelp : t.saveNew}` : i?.display_name ?? t.editSection), j(this.#ve("full-status"), this.#p);
		let _ = [["", t.choosePanel], ...this.#a.map((e) => [e.entry_id, `${e.title}${e.online ? "" : ` (${t.offline})`}`])];
		for (let e of ["target", "tools-target"]) this.#pt(this.#ve(e), [{ rows: _ }], this.#c);
		let v = this.#Ae(), y = this.#nt(this.#c), b = this.#i.find((e) => e.key === this.#te), x = this.#l && !this.#ee && this.#te && this.#r && (!b || b.is_head === !1) ? t.sharedReplaced : this.#l || this.#ee ? p ? i?.follower_count > 0 ? s(t.saveFollowers, { count: i.follower_count }) : t.saveProfile : this.#ee ? i ? t.copyHelp : t.saveNew : t.saveProfile : t.saveNothing;
		j(this.#ve("save-impact"), x), j(this.#ve("assign-panel"), s(t.tryOn, { panel: y || "—" }));
		let S = this.#qe(this.#s), C = i?.is_head === !1 || !!this.#s && this.#z === this.#s && !this.#B, w = S && !this.#l && i?.is_head !== !1 && !!this.#c;
		j(this.#ve("assign-panel-help"), this.#c ? C ? t.revisionHistory : this.#s && !S && !this.#l ? t.openProfileFirst : this.#l || !this.#s ? t.tryNeedsSave : `${s(t.tryOnHelp, { panel: y })}${v ? "" : ` ${t.updatesOnReconnect}.`}` : t.choosePanel), this.#ot();
		let T = [...new Map(this.#i.filter((e) => e.source === "stock" && e.is_head !== !1).map((e) => [e.ref.id, e.display_name])).entries()];
		this.#pt(this.#ve("type"), [{ rows: [["", t.chooseType], ...T] }], this.#ut());
		let E = this.#lt();
		N(this.#ve("type"), !E), N(this.#ve("type-pick"), !E), M(this.#ve("type"), "aria-label", t.profileType);
		let D = this.#ut(), O = this.#dt();
		j(this.#ve("assign-type"), D ? s(O ? t.stopForType : t.useForType, { type: this.#ft(D) }) : s(t.useForType, { type: "—" })), j(this.#ve("assign-type-help"), C && !this.#ee ? t.revisionHistory : this.#s && !S && !this.#l && !this.#ee ? t.openProfileFirst : this.#ee ? t.tryNeedsSave : D ? O ? t.stopForTypeHelp : this.#l || !this.#s ? t.tryNeedsSave : t.useForTypeHelp : E ? t.chooseTypeHelp : this.#l ? t.tryNeedsSave : t.noType), this.#_t(n), j(this.#ve("recovery-for"), this.#c ? s(t.recoveryFor, { panel: y }) : t.choosePanel);
		let k = this.#ve("recovery").value;
		this.#pt(this.#ve("recovery"), [{ rows: [["", t.chooseRecovery], ...this.#M.map((e) => [Be(e.ref), `${e.display_name ?? e.ref.id} · ${String(e.ref.revision).slice(0, 8)}`])] }], k), j(this.#ve("central-recovery-note"), t.centralRecoveryManaged), N(this.#ve("central-recovery-note"), !this.#it?.recovery?.managed);
		for (let e of [
			"library",
			"target",
			"tools-target",
			"recovery",
			"type"
		]) P(this.#ve(e), n);
		P(this.#ve("new"), n || this.#l), P(this.#ve("fork"), n || !this.#s), P(this.#ve("discard"), n || !this.#l);
		for (let e of ["validate", "full-check"]) P(this.#ve(e), n || !v || !this.#b.getValue().trim());
		j(this.#ve("validate-note"), this.#c && !v ? t.validationNeedsPanel : ""), N(this.#ve("validate-note"), !this.#c || v);
		for (let e of ["save", "full-save"]) P(this.#ve(e), n || !this.#l || !this.#r || !this.#_);
		P(this.#ve("delete"), n || this.#l || !this.#_ || i?.can_delete !== !0), P(this.#ve("inspect"), n || !v), P(this.#ve("assign-panel"), n || !this.#_ || !w), P(this.#ve("assign-type"), n || !this.#_ || this.#ee || !S || !D || !O && (!this.#s || this.#l || i?.is_head === !1));
		for (let e of Object.keys(ze)) P(this.#ve(e), n || !this.#tt(e));
		P(this.#ve("open-copy"), n || !this.#ve("recovery").value);
		let A = this.#ve("full");
		if (!A.hidden) {
			let e = this.#e.activeElement;
			e && !e.disabled && A.contains(e) || A.focus?.();
		}
		j(this.#ve("status"), this.#p), N(this.#ve("status"), !this.#p), M(this.#ve("status"), "data-kind", this.#m ? "error" : this.#p === t.valid ? "ok" : "info"), j(this.#ve("detail"), this.#H ? this.#Qe() : this.#h);
	}
}, Ge = "panel_assistant/entity_filter/document/", Ke = 100, qe = 50, B = 50, V = [
	"automatic",
	"pinned",
	"excluded"
], Je = {
	registered: "registrationRegistered",
	missing: "registrationMissing",
	replaced: "registrationReplaced",
	unavailable: "statusUnavailable"
}, Ye = {
	panel_conflict: "inactivePanelConflict",
	previously_served: "inactivePreviouslyServed",
	unverified_import: "inactiveUnverifiedImport"
}, Xe = /^[a-z0-9_]+\.[a-z0-9_]+$/, H = /^[a-f0-9]{64}$/, Ze = /^[a-f0-9]{32}$/, Qe = {
	invalid_entity_id: "invalidEntity",
	invalid_edit: "invalidEdit",
	result_limit: "invalidEdit",
	conflict: "conflict",
	stale_revision: "conflict",
	snapshot_changed: "snapshotChanged",
	stale_incarnation: "staleIncarnation",
	unknown_dashboard: "unknownDashboard",
	not_found: "unknownDashboard",
	unknown_entity: "unknownEntity",
	exclusion_confirmation_required: "confirmationRequired",
	finding_not_found: "findingChanged",
	finding_not_acceptable: "findingNotAcceptable",
	acceptance_confirmation_required: "findingConfirmationRequired",
	retired_not_found: "retiredNotFound",
	retirement_pending: "retirementPending",
	invalid_document: "retiredInvalid",
	removal_pending: "retiredRemovalPending",
	inactive_exclusion_not_found: "inactiveChanged",
	inactive_confirmation_required: "inactiveConfirmationRequired",
	analysis_unavailable: "unavailable",
	storage_error: "storageError",
	unauthorized: "unauthorized"
}, $e = "<div id=\"all-entities\" hidden>\n  <div class=\"profile-toolbar profile-toolbar-start profile-toolbar-compact\">\n    <div class=\"profile-pickers\"><label for=\"ef-dashboard\"><span id=\"ef-dashboard-label\"></span></label><select id=\"ef-dashboard\"></select></div>\n    <div class=\"profile-actions\"><div class=\"profile-action-group\"><button class=\"pbtn\" id=\"ef-reload\" type=\"button\"></button></div></div>\n    <span class=\"profile-toolbar-status\"><span id=\"ef-status\" role=\"status\" aria-live=\"polite\"></span> <span id=\"ef-live-status\" role=\"status\" aria-live=\"polite\"></span></span>\n  </div>\n  <details class=\"disclosure disclosure-line\" id=\"ef-about\"><summary><span class=\"pill\" id=\"ef-preview-label\"></span><span class=\"muted\" id=\"ef-title\"></span><span id=\"ef-about-label\"></span></summary><p id=\"ef-notice\" class=\"note\"></p></details>\n  <details class=\"card\" id=\"ef-entities-card\"><summary id=\"ef-entities-title\"></summary>\n    <div class=\"field-bar\"><label for=\"ef-search\"><span id=\"ef-search-label\"></span></label><input id=\"ef-search\" type=\"search\" autocomplete=\"off\" spellcheck=\"false\"><label for=\"ef-add-id\"><span id=\"ef-add-label\"></span></label><input id=\"ef-add-id\" type=\"text\" autocomplete=\"off\" spellcheck=\"false\" maxlength=\"255\"><button class=\"pbtn\" id=\"ef-add\" type=\"button\"></button></div>\n    <p id=\"ef-entities-help\" class=\"note note-measure\"></p>\n    <div class=\"entity-bulk\"><button class=\"pbtn\" id=\"ef-bulk-pinned\" type=\"button\" data-bulk=\"pinned\"></button><button class=\"pbtn\" id=\"ef-bulk-automatic\" type=\"button\" data-bulk=\"automatic\"></button><button class=\"pbtn\" id=\"ef-bulk-excluded\" type=\"button\" data-bulk=\"excluded\"></button><span class=\"muted\" id=\"ef-selected\" role=\"status\" aria-live=\"polite\"></span></div>\n    <div class=\"tablewrap\"><table class=\"entity-table\"><thead><tr><th class=\"col-select\"><input type=\"checkbox\" id=\"ef-select-page\"></th><th class=\"col-entity\"><button type=\"button\" id=\"ef-sort-entity_id\" data-sort=\"entity_id\"><span id=\"ef-col-entity\"></span></button></th><th class=\"col-access\"><button type=\"button\" id=\"ef-sort-changes\" data-sort=\"changes\"><span id=\"ef-col-changes\"></span> <small id=\"ef-col-changes-period\"></small></button></th><th class=\"col-rate\"><button type=\"button\" id=\"ef-sort-bytes\" data-sort=\"bytes\"><span id=\"ef-col-bytes\"></span> <small id=\"ef-col-bytes-period\"></small></button></th><th class=\"col-reason\" id=\"ef-col-reason\"></th><th class=\"col-last\" id=\"ef-col-last\"></th><th class=\"col-override\" id=\"ef-col-mode\"></th></tr></thead><tbody id=\"ef-entities\"></tbody></table></div>\n    <p class=\"muted\" id=\"ef-no-entities\"></p>\n    <p class=\"note note-measure\" id=\"ef-volume-note\"></p>\n    <div class=\"frow frow-action\"><p id=\"ef-page\" class=\"flabel muted\"></p><div class=\"fctl\"><button class=\"pbtn\" id=\"ef-previous\" type=\"button\"></button><button class=\"pbtn\" id=\"ef-next\" type=\"button\"></button></div></div>\n  </details>\n  <div class=\"card-grid\">\n  <details class=\"card\" id=\"ef-discovery\"><summary id=\"ef-discovery-title\"></summary>\n    <p class=\"note note-measure\" id=\"ef-discovery-help\"></p>\n    <p class=\"note\" id=\"ef-discovery-server\"></p><p class=\"note\" id=\"ef-discovery-panel\"></p><p class=\"note\" id=\"ef-discovery-browser\"></p>\n  </details>\n  <details class=\"card\" id=\"ef-findings-card\"><summary><span id=\"ef-findings-title\"></span><span class=\"pill\" id=\"ef-findings-count\"></span></summary>\n    <p id=\"ef-findings-help\" class=\"note note-measure\"></p>\n    <div id=\"ef-findings\" class=\"row-grid\"></div>\n    <p id=\"ef-no-findings\" class=\"muted\"></p>\n    <div class=\"frow frow-action\"><p id=\"ef-findings-page\" class=\"flabel muted\"></p><div class=\"fctl\"><button class=\"pbtn\" id=\"ef-findings-previous\" type=\"button\"></button><button class=\"pbtn\" id=\"ef-findings-next\" type=\"button\"></button></div></div>\n  </details>\n  <details class=\"card\" id=\"ef-retired-card\"><summary id=\"ef-retired-title\"></summary>\n    <div class=\"frow frow-action\"><p class=\"flabel note\" id=\"ef-retired-help\"></p><div class=\"fctl\"><button class=\"pbtn\" id=\"ef-retired-load\" type=\"button\"></button></div></div>\n    <p class=\"muted\" id=\"ef-retired-status\" role=\"status\" aria-live=\"polite\"></p>\n    <div id=\"ef-retired-items\" class=\"row-grid\"></div>\n    <p class=\"muted\" id=\"ef-retired-empty\"></p>\n    <div class=\"frow frow-action\"><p class=\"flabel muted\" id=\"ef-retired-page\"></p><div class=\"fctl\"><button class=\"pbtn\" id=\"ef-retired-previous\" type=\"button\"></button><button class=\"pbtn\" id=\"ef-retired-next\" type=\"button\"></button></div></div>\n    <div id=\"ef-retired-preview\" hidden>\n      <p class=\"note\" id=\"ef-retired-identity\"></p><p class=\"muted\" id=\"ef-retired-counts\"></p>\n      <div id=\"ef-retired-pins\" class=\"row-grid\"></div><p class=\"muted\" id=\"ef-retired-no-pins\"></p>\n      <div class=\"frow frow-action\"><p class=\"flabel muted\" id=\"ef-retired-pins-page\"></p><div class=\"fctl\"><button class=\"pbtn\" id=\"ef-retired-pins-previous\" type=\"button\"></button><button class=\"pbtn\" id=\"ef-retired-pins-next\" type=\"button\"></button></div></div>\n      <div class=\"frow frow-action\"><p class=\"flabel note\" id=\"ef-retired-target\"></p><div class=\"fctl\"><button class=\"pbtn\" id=\"ef-retired-adopt\" type=\"button\"></button></div></div>\n      <div class=\"frow frow-action\"><p class=\"flabel note\" id=\"ef-retired-remove-help\"></p><div class=\"fctl\"><button class=\"pbtn\" id=\"ef-retired-remove\" type=\"button\"></button></div></div>\n    </div>\n  </details>\n  <details class=\"card\" id=\"ef-detail\"><summary id=\"ef-detail-title\"></summary>\n    <p class=\"note\" id=\"ef-dashboard-title\"></p>\n    <p class=\"note\" id=\"ef-document-key\"></p><p class=\"note\" id=\"ef-registration\"></p>\n    <p class=\"note\" id=\"ef-summary\"></p>\n    <div class=\"frow frow-action\"><p class=\"flabel note\" id=\"ef-observed-count\"></p><div class=\"fctl\"><button class=\"pbtn\" id=\"ef-clear-observed\" type=\"button\"></button></div></div><p class=\"note\" id=\"ef-report-day\"></p>\n    <p class=\"note\" id=\"ef-last-change\"></p>\n    <p class=\"note\" id=\"ef-coverage\"></p><p class=\"note\" id=\"ef-panel-convergence\"></p>\n    <p class=\"note\" id=\"ef-analyzed\"></p>\n  </details>\n  </div>\n</div>", et = "panel_assistant.entity_filter.open", tt = {
	"ef-about": !1,
	"ef-entities-card": !0,
	"ef-discovery": !0,
	"ef-findings-card": !1,
	"ef-retired-card": !1,
	"ef-detail": !1
}, nt = {
	"ef-preview-label": "prototype",
	"ef-notice": "notice",
	"ef-title": "title",
	"ef-dashboard-label": "dashboard",
	"ef-reload": "reload",
	"ef-findings-title": "findings",
	"ef-findings-help": "findingsHelp",
	"ef-no-findings": "noFindings",
	"ef-entities-title": "entities",
	"ef-search-label": "search",
	"ef-add-label": "entityId",
	"ef-add": "addPin",
	"ef-entities-help": "entitiesHelp",
	"ef-no-entities": "noEntities",
	"ef-previous": "previous",
	"ef-next": "next",
	"ef-about-label": "about",
	"ef-findings-previous": "previous",
	"ef-findings-next": "next",
	"ef-detail-title": "details",
	"ef-discovery-title": "discoveryTitle",
	"ef-discovery-help": "discoveryHelp",
	"ef-retired-title": "retiredTitle",
	"ef-retired-help": "retiredHelp",
	"ef-retired-load": "retiredLoad",
	"ef-retired-empty": "retiredEmpty",
	"ef-retired-previous": "previous",
	"ef-retired-next": "next",
	"ef-retired-pins-previous": "previous",
	"ef-retired-pins-next": "next",
	"ef-retired-no-pins": "retiredNoPins",
	"ef-retired-adopt": "retiredAdopt",
	"ef-retired-remove": "retiredRemove",
	"ef-retired-remove-help": "retiredRemoveHelp",
	"ef-clear-observed": "clearObserved",
	"ef-bulk-pinned": "bulkPin",
	"ef-bulk-automatic": "bulkAutomatic",
	"ef-bulk-excluded": "bulkExclude",
	"ef-col-entity": "columnEntity",
	"ef-col-changes": "columnChanges",
	"ef-col-changes-period": "columnPeriod",
	"ef-col-bytes": "columnBytes",
	"ef-col-bytes-period": "columnPeriod",
	"ef-col-reason": "columnReason",
	"ef-col-last": "columnLastRead",
	"ef-col-mode": "columnMode"
}, rt = [
	"entity_id",
	"changes",
	"bytes"
], it = [
	"changes_1h",
	"changes_24h",
	"bytes_1h",
	"bytes_24h"
], at = (e) => e === void 0 || e && typeof e.recorded == "boolean" && it.every((t) => G(e[t]) && typeof e[t + "_rank"] == "number" && e[t + "_rank"] >= 0 && e[t + "_rank"] <= 1), ot = (e) => e >= 1073741824 ? `${(e / 1073741824).toFixed(1)} GB` : e >= 1048576 ? `${(e / 1048576).toFixed(1)} MB` : e >= 1024 ? `${(e / 1024).toFixed(1)} KB` : `${e} B`, st = (e) => `metric-rank rank-${e <= 1 / 3 ? "low" : e <= 2 / 3 ? "mid" : "high"}`, ct = ({ volume: e, ...t }) => t, U = (e, t, n) => {
	let r = document.createElement(e);
	return t !== void 0 && (r.textContent = t), n && r.setAttribute("class", n), r;
}, W = (e) => {
	let t = U("small", void 0, "fact-line"), n = U("span", void 0, "fact-run");
	for (let t of String(e ?? "").split(" · ")) {
		let e = U("span", void 0, "fact");
		e.append(U("span", "·", "fact-sep"), U("span", t)), n.append(e);
	}
	return t.append(n), t;
}, G = (e) => Number.isSafeInteger(e) && e >= 0, lt = (e, t, n) => e && Array.isArray(e.items) && G(e.total) && e.items.length === Math.min(n, Math.max(0, e.total - t)) && e.next_offset === (t + n < e.total ? t + n : null), ut = (e) => e.excluded ? "excluded" : e.pinned ? "pinned" : "automatic", dt = (e) => typeof e.id == "string" && H.test(e.id) && [
	"present",
	"acknowledged",
	"accepted",
	"acceptance_stale"
].every((t) => typeof e[t] == "boolean"), ft = (e, t) => e.present && e.type === "broad_selector" && G(e.size) && !e.accepted && t.analysis_available === !0 && !t.unavailable && typeof e.acceptance_confirmation == "string" && H.test(e.acceptance_confirmation), pt = (e) => typeof e == "string" && Number.isFinite(Date.parse(e)), mt = (e) => {
	let t = e?.document, n = e?.clear_observed_confirmation;
	return t && typeof t.incarnation == "string" && Ze.test(t.incarnation) && G(t.edit_revision) && G(t.revision) && G(t.audit_generation) && G(t.counts?.observed) && n && typeof n.snapshot == "string" && H.test(n.snapshot) && G(n.count) && n.count === t.counts.observed;
}, ht = (e) => mt(e) && e.clear_observed_confirmation.count > 0 && G(e.document.edit_revision + 1) && G(e.document.audit_generation + 1), gt = (e) => e.inactive_exclusion && typeof e.inactive_exclusion.reason == "string" && Object.hasOwn(Ye, e.inactive_exclusion.reason) && pt(e.inactive_exclusion.at), _t = (e) => !e.excluded && gt(e) && typeof e.inactive_exclusion.snapshot == "string" && H.test(e.inactive_exclusion.snapshot) && (!e.static || typeof e.exclusion_confirmation == "string" && H.test(e.exclusion_confirmation)), vt = (e) => e && typeof e.dashboard == "string" && /^[a-z0-9_-]{1,256}$/.test(e.dashboard) && typeof e.identity == "string" && !!e.identity && typeof e.incarnation == "string" && Ze.test(e.incarnation) && pt(e.retired_at), yt = (e) => vt(e) && (e.removal === void 0 || e.removal && typeof e.removal.snapshot == "string" && H.test(e.removal.snapshot) && typeof e.removal.actor == "string" && !!e.removal.actor && pt(e.removal.at)), bt = class {
	#e;
	#t;
	#n = !1;
	#r = [];
	#i = "";
	#a = null;
	#o = !1;
	#s = null;
	#c = !1;
	#l = null;
	#u = "";
	#d = 0;
	#f = 0;
	#p = 0;
	#m = null;
	#h;
	#g = 0;
	#_ = !1;
	#v = /* @__PURE__ */ new Map();
	#y = "entity_id";
	#b = !1;
	#x = null;
	#S = null;
	#C = 0;
	#w = 0;
	#T = null;
	#E = (e) => this.#e.querySelector(`#${e}`);
	get #D() {
		return o("entityFilter", this.#t.hass()?.language);
	}
	#O(e, t = {}) {
		return s(this.#D[e], t);
	}
	#k(e, t) {
		let n = (e) => pt(e) ? new Date(e).toLocaleString() : null, r = e?.server, i = {}, a = n(r?.read_at) ?? n(r?.analyzed_at);
		i["ef-discovery-server"] = a && G(r.static) ? this.#O("discoveryServer", {
			time: a,
			count: r.static
		}) : t.discoveryServerNever;
		for (let [r, a] of [["panel", "discoveryPanel"], ["browser", "discoveryBrowser"]]) {
			let o = e?.[r], s = n(o?.last);
			i["ef-discovery-" + r] = s && G(o.ids) && o.ids > 0 && G(o.outside) ? this.#O(a, {
				count: o.ids,
				time: s,
				outside: o.outside,
				added: G(o.added) ? o.added : 0
			}) : t[a + "None"];
		}
		return i;
	}
	#A(e, t = this.#i) {
		return this.#n && e === this.#p && t === this.#i && this.#h === this.#t.hass()?.connection && this.#t.hass()?.user?.is_admin !== !1;
	}
	constructor(e, t) {
		this.#e = e, this.#t = t, this.#E("ef-dashboard").addEventListener("change", (e) => {
			this.#o || this.#c ? this.#E("ef-dashboard").value = this.#i : this.#L(e.target.value);
		}), this.#E("ef-reload").addEventListener("click", () => {
			!this.#n || this.#o || (this.#M(!0), this.#I(), this.#j());
		}), this.#E("ef-search").addEventListener("input", (e) => {
			this.#u = e.target.value, this.#n && this.#ne();
		}), this.#E("ef-add").addEventListener("click", () => this.#B());
		for (let e of V) this.#E("ef-bulk-" + e).addEventListener("click", () => this.#W(e));
		this.#E("ef-select-page").addEventListener("change", (e) => {
			for (let t of this.#H()) e.target.checked ? this.#v.set(t.entity_id, t) : this.#v.delete(t.entity_id);
			this.#ne();
		});
		for (let e of rt) this.#E("ef-sort-" + e).addEventListener("click", () => this.#U(e));
		let n = this.#E("ef-clear-observed");
		n.addEventListener("click", () => this.#K(n)), this.#E("ef-add-id").addEventListener("keydown", (e) => {
			e.key === "Enter" && (e.preventDefault(), this.#B());
		}), this.#E("ef-previous").addEventListener("click", () => this.#z(Math.max(0, this.#d - Ke), this.#f)), this.#E("ef-next").addEventListener("click", () => {
			this.#a?.entities.next_offset !== null && this.#z(this.#a?.entities.next_offset, this.#f);
		}), this.#E("ef-findings-previous").addEventListener("click", () => this.#z(this.#d, Math.max(0, this.#f - qe))), this.#E("ef-findings-next").addEventListener("click", () => {
			this.#a?.findings.next_offset !== null && this.#z(this.#d, this.#a?.findings.next_offset);
		}), this.#E("ef-retired-load").addEventListener("click", () => this.#Y(null, 0, !0)), this.#E("ef-retired-previous").addEventListener("click", () => this.#Y(null, Math.max(0, this.#C - B))), this.#E("ef-retired-next").addEventListener("click", () => this.#Y(null, this.#x?.retired.next_offset)), this.#E("ef-retired-pins-previous").addEventListener("click", () => {
			this.#S && this.#Y(this.#S.document, Math.max(0, this.#w - B));
		}), this.#E("ef-retired-pins-next").addEventListener("click", () => {
			this.#S && this.#Y(this.#S.document, this.#S.pins.next_offset);
		});
		let r = this.#E("ef-retired-adopt");
		r.addEventListener("click", () => this.#Z(r));
		let i = this.#E("ef-retired-remove");
		i.addEventListener("click", () => this.#Q(i));
		let a = {};
		try {
			a = JSON.parse(localStorage.getItem(et)) ?? {};
		} catch {}
		for (let [e, t] of Object.entries(tt)) {
			let n = this.#E(e);
			n.open = typeof a[e] == "boolean" ? a[e] : t, n.addEventListener("toggle", () => {
				let e = Object.fromEntries(Object.keys(tt).map((e) => [e, !!this.#E(e).open]));
				try {
					localStorage.setItem(et, JSON.stringify(e));
				} catch {}
			});
		}
	}
	show() {
		if (this.#t.hass()?.user?.is_admin === !1) {
			this.hide();
			return;
		}
		let e = this.#t.hass()?.connection;
		this.#n && e === this.#h || (this.#M(!0), this.#h = e, this.#n = !0, this.#p++, this.#o = !1, this.#a = null, this.#J(), this.#c || this.#I()), this.#j(), this.render();
	}
	hide() {
		this.#n = !1, this.#M(!0), this.#_ = !1, this.#p++, this.#a = null, this.#o = !1, this.#v.clear(), this.#J(), this.#E("all-entities").hidden = !0;
	}
	reconnected() {
		this.#g++, this.#M(!1), this.#p++, this.#o = !1, this.#a = null, this.#h = this.#t.hass()?.connection, this.#J(), this.#n && !this.#c && this.#I(), this.#j(), this.render();
	}
	#j() {
		if (!this.#n || this.#t.hass()?.user?.is_admin === !1) return;
		let e = this.#h;
		if (this.#m && this.#m.connection === e) return;
		let t = {
			connection: e,
			epoch: this.#g,
			unsubscribe: null,
			unavailable: !1
		};
		this.#m = t, t.unsubscribe = Promise.resolve().then(() => {
			if (this.#m !== t) return null;
			if (!e?.subscribeMessage) throw Error("subscription unavailable");
			return e.subscribeMessage((e) => {
				this.#m === t && this.#A(this.#p) && e?.type === "invalidate" && (this.#_ = !0, this.#N());
			}, { type: Ge + "subscribe" }, { resubscribe: !1 });
		}), t.unsubscribe.catch(() => {
			this.#m === t && (t.unavailable = !0, this.render());
		});
	}
	#M(e) {
		let t = this.#m;
		this.#m = null, e && t?.unsubscribe?.then((e) => {
			if (typeof e == "function" && (t.epoch === this.#g || t.connection !== this.#h)) return e();
		}).catch(() => {});
	}
	#N() {
		this.#n && this.#_ && !this.#o && !this.#s && !this.#c && this.#I(!0);
	}
	async #P(e, t = {}) {
		return this.#t.hass().callWS({
			type: Ge + e,
			...t
		});
	}
	#F(e, t = !1) {
		this.#l = {
			kind: "error",
			key: Qe[e?.code] ?? "failed"
		}, t && [
			"unknown_entity",
			"invalid_edit",
			"result_limit",
			"invalid_entity_id"
		].includes(e?.code) || (this.#a = null, this.#c = !0);
	}
	async #I(e = !1) {
		let t = ++this.#p, n = e ? this.#d : 0, r = e ? this.#f : 0;
		e || this.#J(), this.#_ = !1, this.#c = !1, this.#o = !0;
		let i = !1;
		e || (this.#a = null, this.#l = {
			kind: "busy",
			key: "loading"
		}, this.render());
		try {
			if (this.#s) try {
				await this.#s;
			} catch {}
			if (!this.#A(t)) return;
			let e = [], a = 0, o = !1;
			do {
				let n = await this.#P("list", {
					offset: a,
					limit: Ke
				});
				if (!this.#A(t)) return;
				if (n?.read_only !== !0 || n.serving !== !1 || !lt(n.documents, a, Ke) || !n.documents.items.every((e) => typeof e.dashboard == "string")) throw Error("invalid document list");
				e.push(...n.documents.items), o ||= !!n.unavailable, a = n.documents.next_offset;
			} while (a !== null);
			this.#r = e;
			let s = this.#i;
			this.#i = e.some((e) => e.dashboard === this.#i) ? this.#i : e[0]?.dashboard ?? "", this.#i !== s && this.#v.clear(), this.#i ? (await this.#R(t, this.#i, n, r, {}, !0), this.#A(t) && (i = !0, this.#l = {
				kind: "ok",
				key: "refreshed"
			})) : this.#l = {
				kind: "error",
				key: o ? "unavailable" : "noDashboards"
			};
		} catch (e) {
			this.#A(t) && this.#F(e);
		} finally {
			this.#A(t) && (i || (this.#a = null), this.#o = !1, this.render(), this.#N());
		}
	}
	async #L(e) {
		if (!this.#n || this.#o || !this.#r.some((t) => t.dashboard === e)) return;
		let t = ++this.#p;
		this.#i = e, this.#a = null, this.#v.clear(), this.#c = !1, this.#u = "", this.#E("ef-search").value = "", this.#o = !0, this.#l = {
			kind: "busy",
			key: "loading"
		}, this.render();
		try {
			await this.#R(t, e, 0, 0), this.#A(t, e) && (this.#l = null);
		} catch (n) {
			this.#A(t, e) && this.#F(n);
		} finally {
			this.#A(t, e) && (this.#o = !1, this.render(), this.#N());
		}
	}
	async #R(e, t, n, r, i = {}, a = !1) {
		let o = await this.#P("get", {
			dashboard: t,
			offset: n,
			limit: Ke,
			findings_offset: r,
			findings_limit: qe,
			volume: !0,
			sort: this.#y,
			descending: this.#b,
			...i
		});
		if (!this.#A(e, t)) return;
		let s = o?.document;
		if (o?.read_only !== !0 || o.serving !== !1 || !H.test(o.snapshot) || s?.dashboard !== t || typeof s.incarnation != "string" || !s.incarnation || !G(s.edit_revision) || !G(s.revision) || !lt(o.entities, n, Ke) || !lt(o.findings, r, qe) || !o.entities.items.every((e) => typeof e.entity_id == "string" && e.entity_id.length <= 255 && Xe.test(e.entity_id) && [
			"static",
			"candidate",
			"pinned",
			"excluded",
			"observed"
		].every((t) => typeof e[t] == "boolean") && at(e.volume)) || o.volume !== void 0 && typeof o.volume?.available != "boolean" || i.incarnation && s.incarnation !== i.incarnation || i.snapshot && o.snapshot !== i.snapshot) throw Error("invalid document page");
		if (a) {
			let i = (e, t) => e ? Math.floor((e - 1) / t) * t : 0, a = Math.min(n, i(o.entities.total, Ke)), c = Math.min(r, i(o.findings.total, qe));
			if (a !== n || c !== r) {
				await this.#R(e, t, a, c, {
					incarnation: s.incarnation,
					snapshot: o.snapshot
				});
				return;
			}
		}
		this.#a = o;
		for (let e of o.entities.items) this.#v.has(e.entity_id) && this.#v.set(e.entity_id, e);
		this.#d = n, this.#f = r;
	}
	async #z(e, t) {
		if (!this.#n || this.#o || !this.#a || !G(e) || !G(t)) return;
		let n = this.#p, r = this.#i, i = {
			incarnation: this.#a.document.incarnation,
			snapshot: this.#a.snapshot
		};
		this.#o = !0, this.#l = {
			kind: "busy",
			key: "loading"
		}, this.render();
		try {
			await this.#R(n, r, e, t, i), this.#A(n, r) && (this.#l = null);
		} catch (e) {
			this.#A(n, r) && this.#F(e);
		} finally {
			this.#A(n, r) && (this.#o = !1, this.render(), this.#N());
		}
	}
	#B() {
		if (!this.#n || this.#o || !this.#a) return;
		let e = this.#E("ef-add-id").value.trim();
		e.length > 255 || !Xe.test(e) ? (this.#l = {
			kind: "error",
			key: "invalidEntity"
		}, this.render()) : this.#V(e, "pinned");
	}
	async #V(e, t, n) {
		if (!this.#n || this.#o || this.#s || !this.#a || !V.includes(t) || n && !this.#a.entities.items.includes(n)) return;
		if (t === "excluded" && n?.inactive_exclusion !== void 0) {
			this.#ne();
			return;
		}
		let r = this.#a.document, i;
		if (t === "excluded") {
			if (!r.analysis_available || r.unavailable || n?.static && !H.test(n.exclusion_confirmation)) {
				this.#l = {
					kind: "error",
					key: "confirmationRequired"
				}, this.render();
				return;
			}
			if (n?.static) {
				if (!window.confirm(this.#O("excludeConfirm", { entity: e }))) {
					this.#ne();
					return;
				}
				i = n.exclusion_confirmation;
			}
		}
		await this.#$("set_mode", {
			entity_id: e,
			mode: t,
			...i ? { exclusion_confirmation: i } : {}
		}, "saved") && (this.#E("ef-add-id").value = "");
	}
	#H() {
		let e = this.#t.hass()?.states, t = this.#u.trim().toLowerCase();
		return (this.#a?.entities.items ?? []).filter((n) => !t || `${n.entity_id} ${e?.[n.entity_id]?.attributes?.friendly_name ?? ""}`.toLowerCase().includes(t));
	}
	#U(e) {
		!rt.includes(e) || !this.#n || this.#o || !this.#a || (this.#b = e === this.#y ? !this.#b : e !== "entity_id", this.#y = e, this.#z(0, this.#f));
	}
	async #W(e) {
		if (!this.#n || this.#o || this.#s || !this.#a || !V.includes(e)) return;
		let t = this.#a.document, n = [...this.#v.values()], r = (e, t) => {
			this.#l = {
				kind: "error",
				key: e,
				values: t
			}, this.render();
		};
		if (!n.length) {
			r("bulkSelectFirst");
			return;
		}
		let i = {};
		if (e === "excluded") {
			let e = n.filter((e) => e.inactive_exclusion !== void 0 && !e.excluded).length;
			if (e) {
				r("bulkInactive", { count: e });
				return;
			}
			let a = n.filter((e) => e.static);
			if (!t.analysis_available || t.unavailable || a.some((e) => !H.test(e.exclusion_confirmation))) {
				r("confirmationRequired");
				return;
			}
			let o = this.#O(n.length === 1 ? "bulkExcludeConfirmOne" : "bulkExcludeConfirmOther", { count: n.length });
			if (!window.confirm(`${o}${a.length ? " " + this.#O("bulkExcludeReferenced", { count: a.length }) : ""}`)) return;
			for (let e of a) i[e.entity_id] = e.exclusion_confirmation;
		}
		await this.#$("set_modes", {
			mode: e,
			entity_ids: n.map((e) => e.entity_id),
			...Object.keys(i).length ? { exclusion_confirmations: i } : {}
		}, "bulkSaved", !0) && (this.#v.clear(), this.#ne());
	}
	async #G(e, t) {
		if (!this.#A(this.#p) || this.#o || this.#s || !this.#a || !this.#a.entities.items.includes(e) || !Array.from(this.#E("ef-entities").children).includes(t) || !_t(e)) return;
		let n = this.#p, r = this.#i, i = this.#a.document;
		window.confirm(this.#O("inactiveConfirm", {
			entity: e.entity_id,
			dashboard: r,
			reason: this.#O(Ye[e.inactive_exclusion.reason]),
			time: new Date(e.inactive_exclusion.at).toLocaleString(),
			impact: e.static ? this.#O("inactiveStaticImpact") : ""
		})) && (!this.#A(n, r) || this.#a?.document !== i || this.#o || this.#s || !this.#a.entities.items.includes(e) || !Array.from(this.#E("ef-entities").children).includes(t) || !_t(e) || await this.#$("activate_exclusion", {
			entity_id: e.entity_id,
			inactive_snapshot: e.inactive_exclusion.snapshot,
			...e.static ? { exclusion_confirmation: e.exclusion_confirmation } : {}
		}, "inactiveSaved", !0));
	}
	async #K(e) {
		let t = this.#p, n = this.#i, r = this.#a, i = r?.clear_observed_confirmation, a = i?.snapshot, o = i?.count, s = () => this.#A(t, n) && this.#a === r && !this.#o && !this.#s && !this.#c && this.#E("ef-clear-observed") === e && ht(r) && r.clear_observed_confirmation === i && i.snapshot === a && i.count === o;
		s() && window.confirm(this.#O("clearObservedConfirm", {
			count: o,
			dashboard: n
		})) && s() && await this.#$("clear_observed", { observed_snapshot: a }, "observedCleared", !0);
	}
	async #q(e, t, n) {
		!this.#A(this.#p) || this.#o || this.#s || !this.#a || !Array.from(this.#E("ef-findings").children).includes(n) || !this.#a.findings.items.includes(e) || !dt(e) || (t !== "acknowledge" || e.present && !e.acknowledged) && (t !== "restore" || e.acknowledged || e.accepted || e.acceptance_stale || !e.present) && [
			"acknowledge",
			"accept",
			"restore"
		].includes(t) && (t !== "accept" || ft(e, this.#a.document) && window.confirm(this.#O("findingAcceptConfirm", {
			size: e.size,
			source: e.source
		}))) && await this.#$("set_finding", {
			finding_id: e.id,
			action: t,
			...t === "accept" ? { acceptance_confirmation: e.acceptance_confirmation } : {}
		}, "findingSaved", !0);
	}
	#J() {
		this.#x = null, this.#S = null, this.#C = 0, this.#w = 0, this.#T = null;
	}
	async #Y(e, t, n = !1, r) {
		if (!this.#A(this.#p) || this.#o || this.#s || !G(t) || e && (!vt(e) || e.removal !== void 0 || (r ? !this.#x?.retired.items.includes(e) || !Array.from(this.#E("ef-retired-items").children).includes(r) : this.#S?.document !== e))) return;
		let i = e ? this.#S : this.#x, a = n ? null : i?.snapshot;
		if (!n && !a) return;
		let o = this.#p, s = this.#i;
		e || (this.#x = null), this.#S = null, this.#o = !0, this.#T = {
			kind: "busy",
			key: "loading"
		}, this.render();
		try {
			let n = await this.#P(e ? "retired/get" : "retired/list", {
				offset: t,
				limit: B,
				...a ? { snapshot: a } : {},
				...e ? {
					dashboard: e.dashboard,
					retired_incarnation: e.incarnation
				} : {}
			});
			if (!this.#A(o, s)) return;
			if (n?.read_only !== !0 || n.serving !== !1 || typeof n.snapshot != "string" || !H.test(n.snapshot) || a && n.snapshot !== a) throw Error("invalid retired snapshot");
			if (e) {
				let r = n.document;
				if (!vt(r) || r.dashboard !== e.dashboard || r.incarnation !== e.incarnation || r.identity !== e.identity || !G(r.edit_revision) || !G(r.counts?.pins) || !G(r.counts?.exclusions) || !lt(n.pins, t, B) || n.pins.total !== r.counts.pins || a && n.pins.total !== i.pins.total || !n.pins.items.every((e) => typeof e.entity_id == "string" && e.entity_id.length <= 255 && Xe.test(e.entity_id) && (e.manual === void 0 || e.manual && V.includes(e.manual.mode) && typeof e.manual.actor == "string" && !!e.manual.actor && pt(e.manual.at)))) throw Error("invalid retired pin page");
				this.#S = n, this.#w = t;
			} else {
				if (!lt(n.retired, t, B) || !n.retired.items.every(yt) || a && n.retired.total !== i.retired.total) throw Error("invalid retired catalogue");
				this.#x = n, this.#C = t;
			}
			this.#T = null;
		} catch (e) {
			this.#A(o, s) && (this.#J(), this.#T = {
				kind: "error",
				key: Qe[e?.code] ?? "failed"
			});
		} finally {
			this.#A(o, s) && (this.#o = !1, this.render(), this.#N());
		}
	}
	#X() {
		return this.#a && this.#S && !this.#c && this.#S.document.dashboard === this.#i && this.#S.document.incarnation !== this.#a.document.incarnation;
	}
	async #Z(e) {
		if (!this.#A(this.#p) || this.#o || this.#s || !this.#X() || this.#E("ef-retired-adopt") !== e) return;
		let t = this.#p, n = this.#i, r = this.#a.document, i = this.#S;
		window.confirm(this.#O("retiredConfirm", {
			pins: i.pins.total,
			dashboard: i.document.dashboard,
			incarnation: i.document.incarnation
		})) && (!this.#A(t, n) || this.#S !== i || this.#a?.document !== r || this.#o || this.#s || !this.#X() || await this.#$("retired/adopt_pins", {
			retired_incarnation: i.document.incarnation,
			retired_snapshot: i.snapshot
		}, "retiredSaved", !0));
	}
	async #Q(e, t, n) {
		let r = this.#p, i = this.#i, a = this.#S, o = t ?? a?.document, s = t?.removal?.snapshot ?? a?.snapshot, c = () => this.#A(r, i) && !this.#o && !this.#s && !this.#c && (t ? yt(t) && t.removal && this.#x?.retired.items.includes(t) && Array.from(this.#E("ef-retired-items").children).includes(n) && Array.from(n.children).some((t) => Array.from(t.children).includes(e)) : this.#S === a && this.#E("ef-retired-remove") === e);
		if (!c() || !vt(o) || typeof s != "string" || !H.test(s) || !window.confirm(this.#O("retiredRemoveConfirm", {
			dashboard: o.dashboard,
			incarnation: o.incarnation
		})) || !c()) return;
		let l = this.#a?.document, u = this.#d, d = this.#f, f = this.#C;
		this.#o = !0, this.#T = {
			kind: "busy",
			key: "saving"
		}, this.render();
		try {
			let e = this.#s = this.#P("retired/remove", {
				dashboard: o.dashboard,
				retired_incarnation: o.incarnation,
				retired_snapshot: s
			}), t;
			try {
				t = await e;
			} finally {
				this.#s === e && (this.#s = null);
			}
			if (!this.#A(r, i)) return;
			if (t?.stored !== !0 || t.serving !== !1 || t.removed !== !0 || t.dashboard !== o.dashboard || t.retired_incarnation !== o.incarnation) throw Error("unconfirmed removal");
			this.#S = null;
			let n, a, c, p = 0;
			do {
				let e = p, t = await this.#P("retired/list", {
					offset: e,
					limit: B,
					...a ? { snapshot: a } : {}
				});
				if (!this.#A(r, i)) return;
				if (t?.read_only !== !0 || t.serving !== !1 || typeof t.snapshot != "string" || !H.test(t.snapshot) || a && t.snapshot !== a || !lt(t.retired, e, B) || !t.retired.items.every(yt) || c !== void 0 && t.retired.total !== c || t.retired.items.some((e) => e.dashboard === o.dashboard && e.incarnation === o.incarnation)) throw Error("unconfirmed removal catalogue");
				a = t.snapshot, c = t.retired.total, e <= f && (n = {
					catalogue: t,
					offset: e
				}), p = t.retired.next_offset;
			} while (p !== null);
			if (l && await this.#R(r, i, u, d, { incarnation: l.incarnation }, !0), !this.#A(r, i)) return;
			this.#x = n.catalogue, this.#C = n.offset, this.#T = {
				kind: "ok",
				key: "retiredRemoved"
			};
		} catch (e) {
			this.#A(r, i) && (this.#S = null, this.#c = !0, this.#T = {
				kind: "error",
				key: Qe[e?.code] ?? "failed"
			});
		} finally {
			this.#A(r, i) && (this.#o = !1, this.render(), this.#N());
		}
	}
	async #$(e, t, n, r = !1) {
		if (this.#c) return !1;
		let i = this.#p, a = this.#i, o = this.#a.document, s = r ? this.#d : 0, c = r ? this.#f : 0, l = e === "retired/adopt_pins", u = e === "activate_exclusion", d = e === "clear_observed", f = e === "set_modes", p = d ? this.#a.clear_observed_confirmation.count : null;
		this.#o = !0, this.#l = {
			kind: "busy",
			key: "saving"
		}, l && (this.#T = this.#l), this.render();
		try {
			let m = this.#s = this.#P(e, {
				dashboard: a,
				incarnation: o.incarnation,
				edit_revision: o.edit_revision,
				...t
			}), h;
			try {
				h = await m;
			} finally {
				this.#s === m && (this.#s = null);
			}
			if (!this.#A(i, a)) return !1;
			let g = e === "set_mode" ? ["entity_id", "mode"] : f ? ["mode"] : u ? ["entity_id"] : l ? ["retired_incarnation"] : d ? [] : ["finding_id", "action"];
			if (h?.stored !== !0 || h.serving !== !1 || h.dashboard !== a || h.incarnation !== o.incarnation || !g.every((e) => h[e] === t[e]) || (f ? !G(h.changed) || !G(h.requested) || h.changed > h.requested || h.requested !== t.entity_ids.length || h.skipped !== void 0 && (!G(h.skipped) || h.changed + h.skipped > h.requested) : typeof h.changed != "boolean") || !G(h.edit_revision) || h.edit_revision !== o.edit_revision + +!!h.changed || !G(h.revision) || h.revision < o.revision) throw Error("unconfirmed storage");
			if (u && (h.mode !== "excluded" || h.changed !== !0)) throw Error("unconfirmed activation");
			if (d && (h.changed !== !0 || h.cleared_observed !== p || !G(h.audit_generation) || h.audit_generation !== o.audit_generation + 1 || h.revision > o.revision + 1)) throw Error("unconfirmed observed clear");
			if (l && (![
				"added",
				"already_pinned",
				"skipped_excluded"
			].every((e) => G(h[e])) || h.changed !== h.added > 0 || h.added + h.already_pinned + h.skipped_excluded !== this.#S.pins.total)) throw Error("invalid adoption counts");
			if (this.#a = null, await this.#R(i, a, s, c, { incarnation: o.incarnation }, r), !this.#A(i, a)) return !1;
			if (this.#a.document.edit_revision < h.edit_revision) throw Error("stale storage readback");
			if (d && (!mt(this.#a) || this.#a.document.counts.observed !== 0 || this.#a.entities.items.some((e) => e.observed) || this.#a.document.edit_revision !== h.edit_revision || this.#a.document.revision !== h.revision || this.#a.document.audit_generation !== h.audit_generation)) throw Error("unconfirmed observed clear readback");
			if (u) {
				let e = this.#a.entities.items.find((e) => e.entity_id === t.entity_id);
				if (this.#a.document.edit_revision !== h.edit_revision || e?.excluded !== !0 || e.pinned !== !1 || e.inactive_exclusion !== void 0) throw Error("unconfirmed activation readback");
			}
			let _ = f ? h.skipped ?? 0 : 0;
			return this.#l = {
				kind: "ok",
				key: _ ? _ === 1 ? "bulkSavedSkippedOne" : "bulkSavedSkippedOther" : n,
				...l ? { values: {
					added: h.added,
					already: h.already_pinned,
					skipped: h.skipped_excluded
				} } : f ? { values: {
					changed: h.changed,
					requested: h.requested,
					skipped: _
				} } : {}
			}, l && (this.#T = this.#l), !0;
		} catch (e) {
			this.#A(i, a) && (this.#F(e, !l && !u && !d), f && this.#c && this.#v.clear(), l && (this.#T = this.#l));
		} finally {
			this.#A(i, a) && (this.#o = !1, this.render(), this.#N());
		}
	}
	#ee(e, t, n) {
		let r = t === 0 && n === null;
		N(this.#E(e + "-previous"), r), N(this.#E(e + "-next"), r);
	}
	#te() {
		let e = this.#D, t = this.#o || !!this.#s, n = this.#T;
		j(this.#E("ef-retired-status"), n ? this.#O(n.key, n.values) : ""), M(this.#E("ef-retired-status"), "data-kind", n?.kind ?? ""), P(this.#E("ef-retired-load"), t), N(this.#E("ef-retired-empty"), !this.#x || this.#x.retired.total !== 0);
		let r = this.#t.hass()?.language, i = F(this.#E("ef-retired-items"), this.#x?.retired.items ?? [], (e) => e.incarnation, (e) => JSON.stringify([e, r]), (t, n) => {
			let r = U("div", void 0, "frow frow-action");
			r.setAttribute("data-retired", t.incarnation);
			let i = U("div", void 0, "flabel");
			i.append(U("span", t.dashboard), W(this.#O("retiredAt", {
				time: new Date(t.retired_at).toLocaleString(),
				incarnation: t.incarnation
			})));
			let a = U("div", void 0, "fctl"), o = U("button", e.retiredInspect, "pbtn");
			if (o.setAttribute("type", "button"), o.setAttribute("data-action", "inspect"), o.addEventListener("click", () => this.#Y(n(), 0, !0, r)), a.append(o), r.controls = { inspect: o }, t.removal) {
				i.append(W(this.#O("retiredRemovalMarker", {
					actor: t.removal.actor,
					time: new Date(t.removal.at).toLocaleString()
				})));
				let o = U("button", e.retiredRemoveRetry, "pbtn");
				o.setAttribute("type", "button"), o.setAttribute("data-action", "retry-remove"), o.addEventListener("click", () => this.#Q(o, n(), r)), a.append(o), r.controls.retry = o;
			}
			return r.append(i, a), r;
		});
		for (let e of i) P(e.controls.inspect, t || e.item.removal !== void 0), e.controls.retry && P(e.controls.retry, t || this.#c);
		for (let [e, n, r] of [[
			"ef-retired",
			this.#x?.retired,
			this.#C
		], [
			"ef-retired-pins",
			this.#S?.pins,
			this.#w
		]]) j(this.#E(e + "-page"), n ? this.#O("page", {
			first: n.items.length ? r + 1 : 0,
			last: r + n.items.length,
			total: n.total
		}) : ""), P(this.#E(e + "-previous"), t || !n || r === 0), P(this.#E(e + "-next"), t || !n || n.next_offset === null), this.#ee(e, r, n ? n.next_offset : null);
		N(this.#E("ef-retired-preview"), !this.#S), P(this.#E("ef-retired-remove"), t || this.#c || !this.#S);
		let a = this.#X();
		if (N(this.#E("ef-retired-adopt"), !a), P(this.#E("ef-retired-adopt"), t || !a), j(this.#E("ef-retired-target"), a ? "" : e.retiredTargetRequired), F(this.#E("ef-retired-pins"), this.#S?.pins.items ?? [], (e) => e.entity_id, (e) => JSON.stringify([e, r]), (t) => {
			let n = U("div", void 0, "frow"), r = U("div", void 0, "flabel");
			return r.append(U("span", t.entity_id)), t.manual && r.append(W(this.#O("retiredAttribution", {
				mode: e[t.manual.mode],
				actor: t.manual.actor,
				time: new Date(t.manual.at).toLocaleString()
			}))), n.append(r), n;
		}), !this.#S) return;
		let o = this.#S.document;
		j(this.#E("ef-retired-identity"), `${o.dashboard} · ${this.#O("retiredAt", {
			time: new Date(o.retired_at).toLocaleString(),
			incarnation: o.incarnation
		})}`), j(this.#E("ef-retired-counts"), this.#O("retiredCounts", o.counts)), N(this.#E("ef-retired-no-pins"), this.#S.pins.total !== 0);
	}
	#ne() {
		let e = this.#E("ef-entities");
		if (!this.#a) {
			F(e, [], () => "", () => "", () => null);
			for (let e of V) P(this.#E("ef-bulk-" + e), !0);
			P(this.#E("ef-select-page"), !0), j(this.#E("ef-selected"), ""), j(this.#E("ef-volume-note"), ""), j(this.#E("ef-page"), ""), P(this.#E("ef-previous"), !0), P(this.#E("ef-next"), !0), this.#ee("ef", 0, null), N(this.#E("ef-no-entities"), !0);
			return;
		}
		let t = this.#D, n = this.#t.hass()?.states, r = this.#t.hass()?.language, i = this.#H(), a = (e, ...t) => {
			let n = U("td", void 0, e);
			return n.append(...t), n;
		}, o = F(e, i, (e) => e.entity_id, (e) => JSON.stringify([
			ct(e),
			n?.[e.entity_id]?.attributes?.friendly_name ?? null,
			r
		]), (e, r) => {
			let i = e.entity_id, o = e.inactive_exclusion !== void 0, s = U("tr");
			s.setAttribute("data-entity-row", i);
			let c = U("input");
			c.setAttribute("type", "checkbox"), c.setAttribute("data-select", i), c.setAttribute("aria-label", this.#O("selectEntity", { entity: i })), c.addEventListener("change", () => {
				c.checked ? this.#v.set(i, r()) : this.#v.delete(i), this.#ne();
			});
			let l = n?.[i]?.attributes?.friendly_name, u = a("col-entity");
			l && u.append(U("span", l, "entity-name"));
			let d = U("code", i);
			d.setAttribute("title", i), u.append(d), o && u.append(W(gt(e) ? this.#O("inactiveLabel", {
				reason: t[Ye[e.inactive_exclusion.reason]],
				time: new Date(e.inactive_exclusion.at).toLocaleString()
			}) : t.inactiveUnknown));
			let f = U("small", this.#O("lastReadReportDay", { day: G(e.last_read_report_day) ? this.#O("reportDay", { day: e.last_read_report_day }) : t.statusUnavailable }), "entity-last");
			u.append(f);
			let p = [
				e.static ? ["▦", t.configReference] : null,
				e.candidate ? ["◌", t.candidate] : null,
				e.observed ? ["↯", t.observed] : null
			].filter(Boolean);
			p.length || p.push(["●", t.manual]);
			let m = U("span", p.map((e) => e[1]).join("\xA0· "), "reason-text");
			m.setAttribute("title", m.textContent);
			let h = U("span", void 0, "reason-icons");
			for (let [e, t] of p) {
				let n = U("span", e, "reason-icon");
				n.setAttribute("title", t), n.setAttribute("aria-label", t), h.append(n);
			}
			let g = U("span", G(e.last_read_report_day) ? this.#O("reportDay", { day: e.last_read_report_day }) : t.statusUnavailable);
			g.setAttribute("data-report-day", "");
			let _ = U("select");
			_.setAttribute("aria-label", this.#O("modeFor", { entity: i })), _.setAttribute("data-entity", i);
			for (let e of V) {
				if (o && e === "excluded") continue;
				let n = U("option", t[e]);
				n.value = e, _.append(n);
			}
			_.value = ut(e), _.addEventListener("change", (e) => this.#V(i, e.target.value, r()));
			let v = a("col-override", _);
			if (s.controls = [_], _t(e)) {
				let e = U("button", t.activateExclusion, "pbtn");
				e.setAttribute("type", "button"), e.setAttribute("data-action", "activate-exclusion"), e.addEventListener("click", () => this.#G(r(), s)), v.append(e), s.controls.push(e);
			}
			return s.pick = c, s.traffic = [a("col-access"), a("col-rate")], s.append(a("col-select", c), u, ...s.traffic, a("col-reason", m, h), a("col-last", g), v), s;
		}), s = this.#a.volume?.available === !0, c = (e) => e.toLocaleString(r);
		for (let e of o) {
			e.controls[0].value !== ut(e.item) && (e.controls[0].value = ut(e.item));
			for (let t of e.controls) P(t, this.#o || this.#c);
			e.pick.checked !== this.#v.has(e.item.entity_id) && (e.pick.checked = this.#v.has(e.item.entity_id)), P(e.pick, this.#o || this.#c);
			let n = s ? e.item.volume : void 0, i = JSON.stringify([n ?? null, r]);
			if (e.trafficSignature !== i) {
				e.trafficSignature = i;
				let [r, a] = e.traffic, o = (e, t, r) => e.replaceChildren(U("span", r(n[t + "_1h"]), st(n[t + "_1h_rank"])), " / ", U("span", r(n[t + "_24h"]), st(n[t + "_24h_rank"])));
				n?.recorded ? (o(r, "changes", c), o(a, "bytes", ot)) : (r.replaceChildren(U("span", n ? t.notRecorded : "—", "muted")), a.replaceChildren(U("span", "—", "muted")));
			}
		}
		let l = this.#v.size;
		j(this.#E("ef-selected"), l ? this.#O(l === 1 ? "selectedOne" : "selectedOther", { count: l }) : t.selectedNone);
		let u = this.#E("ef-select-page"), d = i.filter((e) => this.#v.has(e.entity_id)).length;
		u.checked = i.length > 0 && d === i.length, u.indeterminate = d > 0 && d < i.length, M(u, "aria-label", t.selectPage), P(u, this.#o || this.#c || !i.length);
		let f = !this.#o && !this.#c;
		for (let e of V) P(this.#E("ef-bulk-" + e), !f || !l);
		for (let e of rt) {
			let t = this.#E("ef-sort-" + e), n = e === this.#y;
			M(t, "class", n ? "sorted" : ""), M(t, "data-dir", n ? this.#b ? "desc" : "asc" : "");
		}
		j(this.#E("ef-volume-note"), s ? t.volumeNote : t.volumeUnavailable), N(this.#E("ef-no-entities"), i.length !== 0), j(this.#E("ef-page"), this.#O("page", {
			first: this.#a.entities.items.length ? this.#d + 1 : 0,
			last: this.#d + this.#a.entities.items.length,
			total: this.#a.entities.total
		})), P(this.#E("ef-previous"), this.#o || this.#d === 0), P(this.#E("ef-next"), this.#o || this.#a.entities.next_offset === null), this.#ee("ef", this.#d, this.#a.entities.next_offset);
	}
	render() {
		if (this.#t.hass()?.user?.is_admin === !1) {
			this.hide();
			return;
		}
		if (N(this.#E("all-entities"), !this.#n), !this.#n) return;
		let e = this.#D;
		for (let [t, n] of Object.entries(nt)) j(this.#E(t), e[n]);
		let t = this.#E("ef-dashboard"), n = JSON.stringify(this.#r.map((e) => e.dashboard));
		if (t.dataset.options !== n) {
			t.dataset.options = n, t.replaceChildren();
			for (let e of this.#r) {
				let n = U("option", e.dashboard);
				n.value = e.dashboard, t.append(n);
			}
		}
		t.value !== this.#i && (t.value = this.#i), P(t, this.#o || this.#c || !this.#r.length), P(this.#E("ef-reload"), this.#o);
		for (let e of [
			"ef-add",
			"ef-add-id",
			"ef-search"
		]) P(this.#E(e), this.#o || this.#c || !this.#a);
		P(this.#E("ef-clear-observed"), this.#o || !!this.#s || this.#c || !ht(this.#a));
		for (let e of [
			"ef-entities-card",
			"ef-discovery",
			"ef-findings-card",
			"ef-detail"
		]) N(this.#E(e), !this.#a);
		let r = this.#l?.kind === "ok" && ![
			"findingSaved",
			"retiredSaved",
			"inactiveSaved",
			"observedCleared"
		].includes(this.#l.key) && this.#a && !this.#a.document.analysis_available ? {
			kind: "error",
			key: "unavailable"
		} : this.#l ?? (this.#a && !this.#a.document.analysis_available ? {
			kind: "error",
			key: "unavailable"
		} : null);
		j(this.#E("ef-status"), r ? this.#O(r.key, r.values) : ""), M(this.#E("ef-status"), "data-kind", r?.kind ?? ""), j(this.#E("ef-live-status"), this.#m?.unavailable ? e.liveUnavailable : ""), this.#te(), this.#ne();
		let i = this.#a?.document, a = {};
		if (i) {
			let t = i.last_change;
			Object.assign(a, {
				"ef-dashboard-title": this.#O("documentTitle", { title: i.registration_status === "registered" && typeof i.title == "string" && i.title.trim() ? i.title : e.statusUnavailable }),
				"ef-document-key": this.#O("documentKey", { key: i.dashboard }),
				"ef-registration": this.#O("registrationStatus", { status: e[typeof i.registration_status == "string" && Object.hasOwn(Je, i.registration_status) ? Je[i.registration_status] : "statusUnavailable"] }),
				"ef-observed-count": this.#O("observedCount", { count: G(i.counts?.observed) ? i.counts.observed : e.statusUnavailable }),
				"ef-report-day": this.#O("reportDay", { day: G(i.report_day) ? i.report_day : e.statusUnavailable }),
				"ef-last-change": t && pt(t.at) && G(t.added) && G(t.removed) && Array.isArray(t.reasons) && t.reasons.every((e) => typeof e == "string" && e.trim()) ? this.#O("lastChange", {
					time: new Date(t.at).toLocaleString(),
					added: t.added,
					removed: t.removed,
					reasons: t.reasons.map((e) => e.replaceAll("_", " ")).join(", ")
				}) : this.#O("lastChangeUnavailable", { status: e.statusUnavailable }),
				"ef-coverage": this.#O("coverageStatus", { status: i.coverage?.status === "unqualified" ? e.coverageUnqualified : e.statusUnavailable }),
				"ef-panel-convergence": this.#O("panelConvergence", { status: e.statusUnavailable }),
				"ef-summary": this.#O("summary", {
					static: i.counts?.static ?? 0,
					candidates: i.counts?.candidates ?? 0,
					pins: i.counts?.pins ?? 0,
					exclusions: i.counts?.exclusions ?? 0
				}) + (G(i.counts?.inactive_exclusions) ? ` · ${this.#O("inactiveCount", { count: i.counts.inactive_exclusions })}` : ""),
				"ef-analyzed": i.analyzed_at ? this.#O("analyzedAt", {
					time: new Date(i.analyzed_at).toLocaleString(),
					revision: i.revision
				}) : e.notAnalyzed,
				...this.#k(i.discovery, e),
				"ef-findings-count": String(this.#a.findings.total),
				"ef-findings-page": this.#O("page", {
					first: this.#a.findings.items.length ? this.#f + 1 : 0,
					last: this.#f + this.#a.findings.items.length,
					total: this.#a.findings.total
				})
			});
		}
		for (let e of [
			"ef-dashboard-title",
			"ef-document-key",
			"ef-registration",
			"ef-observed-count",
			"ef-report-day",
			"ef-last-change",
			"ef-coverage",
			"ef-panel-convergence",
			"ef-summary",
			"ef-analyzed",
			"ef-findings-count",
			"ef-discovery-server",
			"ef-discovery-panel",
			"ef-discovery-browser",
			"ef-findings-page"
		]) j(this.#E(e), a[e] ?? "");
		N(this.#E("ef-no-findings"), !i || this.#a.findings.items.length !== 0), P(this.#E("ef-findings-previous"), !i || this.#o || this.#f === 0), P(this.#E("ef-findings-next"), !i || this.#o || this.#a.findings.next_offset === null), this.#ee("ef-findings", this.#f, i ? this.#a.findings.next_offset : null);
		let o = this.#t.hass()?.language, s = F(this.#E("ef-findings"), this.#a?.findings.items ?? [], (e) => typeof e.id == "string" ? e.id : JSON.stringify(e), (e) => JSON.stringify([
			e,
			ft(e, i),
			o
		]), (t, n) => {
			let r = U("div", void 0, "frow frow-compact");
			r.controls = [];
			let a = U("div", void 0, "flabel");
			if (a.append(U("span", String(t.type ?? "").replaceAll("_", " ")), U("small", t.reason)), a.append(W(this.#O("findingSource", {
				view: t.view ?? e.dashboard,
				source: t.source
			}))), t.size !== null && t.size !== void 0 && a.append(W(t.limit == null ? this.#O("findingSize", { size: t.size }) : this.#O("findingLimit", {
				size: t.size,
				limit: t.limit
			}))), r.append(a), dt(t)) {
				r.setAttribute("data-finding", t.id), r.setAttribute("class", "frow frow-action");
				let o = [
					t.acknowledged ? e.findingAcknowledged : null,
					t.accepted ? e.findingAccepted : null,
					t.acceptance_stale ? e.findingStale : null,
					t.present ? null : e.findingAbsent
				].filter(Boolean);
				a.append(W(o.length ? o.join(" · ") : e.findingPending));
				let s = U("div", void 0, "fctl"), c = [
					t.present && !t.acknowledged ? "acknowledge" : null,
					ft(t, i) ? "accept" : null,
					t.acknowledged || t.accepted || t.acceptance_stale || !t.present ? "restore" : null
				].filter(Boolean);
				for (let t of c) {
					let i = U("button", e[{
						acknowledge: "findingAcknowledge",
						accept: "findingAccept",
						restore: "findingRestore"
					}[t]], "pbtn");
					i.setAttribute("type", "button"), i.setAttribute("data-action", t), i.addEventListener("click", () => this.#q(n(), t, r)), s.append(i), r.controls.push(i);
				}
				r.append(s);
			}
			return r;
		});
		for (let e of s) for (let t of e.controls) P(t, this.#o || this.#c);
	}
}, xt = "panel_assistant/overview", St = "panel_assistant/overview/command", Ct = "panel_assistant/overview/screen", wt = [
	"dashboard",
	"identify",
	"view",
	"reboot"
], Tt = {
	dashboard: [
		"dashboard",
		"sending",
		"sentShort"
	],
	identify: [
		"identify",
		"identifying",
		"identifying"
	]
}, Et = { dashboard: "dashboard_or_reload" }, Dt = [
	[
		"ov-back",
		"back",
		"back",
		"back"
	],
	[
		"ov-home",
		"dashboard",
		"dashboard_or_reload",
		"dashboard"
	],
	[
		"ov-launcher",
		"launcher",
		"launcher",
		"launcher"
	],
	[
		"ov-settings",
		"android_settings",
		"android_settings",
		"androidSettings"
	]
], Ot = 6, kt = 34, At = [
	["diag_cpu", "cpu"],
	["diag_memory", "memory"],
	["diag_soc_temp", "soc"],
	["diag_wifi_rssi", "wifi"]
], jt = 2200, Mt = 6e3, Nt = 1e4, Pt = 4e3, Ft = /* @__PURE__ */ new Set([
	"another_home_assistant",
	"cannot_reach_home_assistant",
	"certificate_untrusted",
	"not_signed_in"
]), It = (e) => `/panel-assistant/${e}`, Lt = "\n  .all .ov-summary{display:flex;flex-wrap:wrap;align-items:center;gap:8px 10px;margin:0 0 16px;font-size:.88rem;color:var(--text-soft)}\n  .all .ov-summary b{color:var(--text)}\n  /* Not a .cards wall: cards keep the panels' order across rows, so nothing jumps when one changes. */\n  /* --ov-min is the widest button row in the current language, measured, so a card's row never wraps. */\n  .all .ov-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,max(282px,var(--ov-min,282px))),1fr));gap:18px;align-items:start}\n  .all .ov-card{margin:0;padding:0 16px 14px;display:flex;flex-direction:column;min-width:0}\n  .all .ov-card h2{display:flex;align-items:center;gap:8px;margin-bottom:0}\n  .all .ov-card h2 a{color:inherit;text-decoration:none;flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}\n  .all .ov-card h2 a:hover{text-decoration:underline}\n  .all .ov-card h2 .pr-chip{text-transform:none;letter-spacing:0;font-weight:600}\n  .all .ov-where{font-size:.82rem;color:var(--dim);margin:0 0 4px;overflow-wrap:anywhere}\n  /* The product picture beside the four lines under the title: one fixed square on every card, so cards\n     line up; the picture keeps its own shape inside it on a transparent background. */\n  .all .ov-card{container-type:inline-size}\n  .all .ov-top{display:grid;grid-template-columns:112px minmax(0,1fr);column-gap:14px;align-items:center;margin-top:10px}\n  .all .ov-hero{width:112px;height:112px;display:flex;align-items:center;justify-content:center}\n  .all .ov-hero img{display:block;max-width:100%;max-height:100%;object-fit:contain}\n  .all .ov-hero.icon img{width:52%;height:52%;opacity:.85}\n  @container (max-width:419px){.all .ov-top{grid-template-columns:minmax(0,1fr)}.all .ov-hero{display:none}}\n  .all .ov-band{display:flex;gap:8px;align-items:baseline;justify-content:space-between;margin:8px -16px 2px;padding:8px 16px;background:var(--setup-bg);color:var(--setup-fg);font-size:.82rem;line-height:1.35}\n  .all .ov-band a{color:var(--setup-link);font-weight:600;white-space:nowrap}\n  .all .ov-info{display:flex;flex-direction:column;margin:4px 0 0}\n  .all .ov-info a{display:grid;grid-template-columns:76px minmax(0,1fr) 12px;gap:8px;align-items:baseline;padding:5px 6px;margin:0 -6px;border-radius:6px;color:var(--text);text-decoration:none;font-size:.85rem}\n  .all .ov-info a:hover,.all .ov-diag a:hover{background:var(--hover)}\n  .all .ov-k{color:var(--dim);font-size:.78rem}\n  .all .ov-v{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}\n  .all .ov-info .ov-v{white-space:normal}\n  .all .ov-info .ov-v>span{white-space:nowrap}\n  .all .ov-info .ov-v small{color:var(--fg-warn);font-weight:600;font-size:.72rem;margin-left:6px;white-space:nowrap}\n  .all .ov-go{color:var(--dim);font-size:.75rem;opacity:.6}\n  .all .ov-diag{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:6px;margin:10px 0 2px;padding:8px 0 0;border-top:1px solid var(--config-divider)}\n  .all .ov-diag a{display:flex;flex-direction:column;gap:1px;padding:4px 6px;margin:0 -2px;border-radius:6px;text-decoration:none;color:var(--text);min-width:0}\n  .all .ov-diag .ov-k{font-size:.68rem;text-transform:uppercase;letter-spacing:.04em}\n  .all .ov-diag .ov-v{font-size:.94rem;font-weight:600;font-variant-numeric:tabular-nums}\n  .all .ov-diag .ov-v.none{color:var(--dim);font-weight:400}\n  .all .ov-diag .ov-v small{font-size:.68rem;font-weight:400;color:var(--text-soft);margin-left:2px}\n  .all .ov-ctl{margin-top:10px;padding-top:10px;border-top:1px solid var(--config-divider);display:flex;flex-direction:column;gap:10px}\n  .all .ov-screen{display:flex;align-items:center;gap:10px;font-size:.85rem}\n  .all .ov-screen>span:first-child{color:var(--text-soft);min-width:48px}\n  .all .ov-switch{position:relative;display:inline-flex}\n  .all .ov-screen input[type=range]{flex:1;min-width:0;accent-color:var(--primary)}\n  .all .ov-pct{width:38px;text-align:right;font-variant-numeric:tabular-nums;color:var(--text-soft)}\n  .all .ov-btns{display:flex;flex-wrap:wrap;gap:6px}\n  .all .ov-btns .pbtn{white-space:nowrap}\n  .all .ov-measure{position:absolute;left:-9999px;top:0;visibility:hidden;pointer-events:none;flex-wrap:nowrap;width:max-content}\n  /* A button keeps its word and its width while it works, so a press never moves the card. */\n  .all .ov-btns .pbtn{position:relative}\n  .all .ov-btns .pbtn.busy{color:var(--accent);border-color:currentColor;animation:ov-pulse .9s ease-in-out infinite alternate}\n  .all .ov-btns .pbtn.done{color:var(--fg-ok);border-color:currentColor}\n  .all .ov-btns .pbtn.done::after{content:\"✓\";position:absolute;top:-7px;right:-7px;width:16px;height:16px;border-radius:50%;background:var(--fg-ok);color:#fff;font-size:11px;line-height:16px;text-align:center}\n  .all .ov-btns .pbtn.fail{color:var(--fg-bad);border-color:currentColor}\n  @keyframes ov-pulse{from{opacity:1}to{opacity:.55}}\n  @media (prefers-reduced-motion:reduce){.all .ov-btns .pbtn.busy{animation:none}}\n  .all .ov-live{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap}\n  .all .ov-btns .ov-reboot{margin-left:auto}\n  .all .pbtn.danger.confirm{background:var(--crit-bg)}\n  .all .ov-why,.all .ov-error{font-size:.78rem;color:var(--dim);margin:0}\n  .all .ov-error{color:var(--fg-bad)}\n  .all .ov-dialog{box-sizing:border-box;width:min(600px,calc(100% - 24px));max-height:calc(100% - 24px);overflow:auto;border:1px solid var(--card-border);border-radius:12px;padding:14px 16px 16px;background:var(--card);color:var(--text)}\n  .all .ov-dialog::backdrop{background:rgba(0,0,0,.6)}\n  .all .ov-dialog-head,.all .ov-dialog-foot{display:flex;flex-wrap:wrap;align-items:center;gap:8px}\n  .all .ov-dialog-head b{font-size:1rem}\n  .all .ov-dialog-head .ov-grow,.all .ov-dialog-foot .ov-grow{flex:1}\n  /* The picture's own box is the drawn screenshot (no letterbox), so a click maps straight to a panel pixel. */\n  .all .ov-shot{display:flex;justify-content:center;align-items:center;width:100%;margin:10px 0 6px;padding:0;border:1px solid var(--border-strong);border-radius:8px;background:#000;min-height:120px}\n  .all .ov-shot img{display:block;max-width:100%;max-height:70vh;width:auto;height:auto;cursor:crosshair}\n  .all .ov-shot.view-only img{cursor:default}\n  .all .ov-shot[aria-busy=true]{opacity:.7}\n  .all .ov-shot-status{margin:0 0 10px;font-size:.82rem;color:var(--text-soft);min-height:1.2em}\n  @media (max-width:600px){.all .ov-grid{grid-template-columns:minmax(0,1fr);gap:14px}}\n", Rt = "<div id=\"all-overview\" hidden>\n    <div id=\"ov-summary\" class=\"ov-summary\" role=\"status\"></div>\n    <div id=\"ov-grid\" class=\"ov-grid\"></div>\n    <div id=\"ov-measure\" class=\"ov-btns ov-measure\" aria-hidden=\"true\"></div>\n    <p id=\"ov-empty\" class=\"muted\" hidden></p>\n    <dialog id=\"ov-dialog\" class=\"ov-dialog\" aria-labelledby=\"ov-dialog-title\">\n      <div class=\"ov-dialog-head\"><b id=\"ov-dialog-title\"></b><span id=\"ov-dialog-where\" class=\"muted\"></span><span class=\"ov-grow\"></span><button id=\"ov-refresh\" class=\"pbtn\" type=\"button\"></button><button id=\"ov-close\" class=\"pbtn\" type=\"button\"></button></div>\n      <button id=\"ov-shot\" class=\"ov-shot\" type=\"button\"><img id=\"ov-shot-img\" alt=\"\"></button>\n      <p id=\"ov-shot-status\" class=\"ov-shot-status\" role=\"status\" aria-live=\"polite\"></p>\n      <div class=\"ov-dialog-foot\"><button id=\"ov-back\" class=\"pbtn\" type=\"button\"></button><button id=\"ov-home\" class=\"pbtn\" type=\"button\"></button><button id=\"ov-launcher\" class=\"pbtn\" type=\"button\"></button><button id=\"ov-settings\" class=\"pbtn\" type=\"button\"></button><span class=\"ov-grow\"></span><span id=\"ov-screen-label\" class=\"muted\"></span><label class=\"ov-switch\"><input id=\"ov-screen\" type=\"checkbox\"><span class=\"toggle\"></span></label></div>\n    </dialog>\n  </div>";
function K(e, t, n) {
	let r = document.createElement(e);
	return t && r.setAttribute("class", t), n !== void 0 && (r.textContent = n), r;
}
function zt(e) {
	return !(e?.defaultPrevented || e?.button > 0 || e?.metaKey || e?.ctrlKey || e?.shiftKey || e?.altKey);
}
function Bt(e, t = Date.now()) {
	let n = Date.parse(e);
	if (!Number.isFinite(n)) return "";
	let r = Math.max(0, Math.floor((t - n) / 6e4)), i = Math.floor(r / 1440), a = Math.floor(r % 1440 / 60), o = r % 60;
	return i ? `${i} d ${a} h` : a ? `${a} h ${o} min` : r ? `${o} min` : "<1 min";
}
function Vt(e) {
	if (!e || e.value === null || e.value === void 0 || e.value === "") return null;
	let t = Number(e.value), n = String(Number.isFinite(t) ? Math.round(t) : e.value);
	return e.unit ? e.unit === "%" ? `${n}%` : `${n} ${e.unit}` : n;
}
function Ht(e) {
	return e.state === "restarting" || String(e.status ?? "").startsWith("restarting_") ? ["run", "statusRestarting"] : e.state === "not_loaded" ? ["bad dot", "statusNotLoaded"] : e.state === "offline" ? ["bad dot", "statusOffline"] : e.issues?.length || Ft.has(e.status) ? ["wait dot", "statusAttention"] : ["ok", e.status === "connected" ? "statusConnected" : "statusOnline"];
}
function Ut(e) {
	return e && typeof e.entry_id == "string" && /^[A-Za-z0-9_-]{1,64}$/.test(e.entry_id) && typeof e.title == "string";
}
var Wt = class {
	#e;
	#t;
	#n = !1;
	#r = null;
	#i = null;
	#a = /* @__PURE__ */ new Map();
	#o = null;
	#s = !1;
	#c = !1;
	#l = "";
	#u = (e) => this.#e.querySelector(`#${e}`);
	constructor(e, t) {
		this.#e = e, this.#t = t;
		let n = this.#u("ov-dialog");
		this.#u("ov-close").addEventListener("click", () => this.#v()), n.addEventListener("close", () => {
			this.#o = null, this.#b(!1);
		}), n.addEventListener("cancel", () => {
			this.#o = null, this.#b(!1);
		}), this.#u("ov-refresh").addEventListener("click", () => this.#S()), this.#u("ov-shot").addEventListener("click", (e) => this.#C(e));
		for (let [e, , t] of Dt) this.#u(e).addEventListener("click", () => this.#w(t));
		this.#u("ov-screen").addEventListener("change", (e) => {
			let t = this.#o?.entryId;
			t && this.#a.get(t)?.screen(!!(e?.target?.checked ?? this.#u("ov-screen").checked));
		});
	}
	get #d() {
		return o("overview", this.#t.hass()?.language);
	}
	get dark() {
		return this.#t.hass()?.themes?.darkMode === !0;
	}
	get cards() {
		return this.#i;
	}
	show() {
		this.#n || (this.#n = !0, this.#f(), this.#p(), this.render());
	}
	hide() {
		this.#n && (this.#n = !1, this.#v(), this.#m(!0), this.render());
	}
	reconnected() {
		this.#m(!1), this.#p();
	}
	localized() {
		this.#n && this.render();
	}
	#f() {
		let e = this.#t.hass();
		this.#c || typeof e?.loadBackendTranslation != "function" || (this.#c = !0, Promise.resolve().then(() => e.loadBackendTranslation("issues", "panel_assistant")).then(() => this.render(), () => {}));
	}
	#p() {
		let e = this.#t.hass();
		if (!this.#n || !e?.connection?.subscribeMessage) {
			this.#m(!0);
			return;
		}
		if (this.#r?.connection === e.connection) return;
		this.#m(!0);
		let t = {
			connection: e.connection,
			unsubscribe: null
		};
		this.#r = t, t.unsubscribe = Promise.resolve().then(() => e.connection.subscribeMessage((e) => {
			this.#r === t && Array.isArray(e?.panels) && (this.#i = e.panels.filter(Ut).slice(0, 200), this.render());
		}, { type: xt }, { resubscribe: !1 })), t.unsubscribe.catch(() => {
			this.#r === t && (this.#r = null);
		});
	}
	#m(e) {
		let t = this.#r;
		this.#r = null, e && t?.unsubscribe?.then((e) => e()).catch(() => {});
	}
	async command(e, t, n) {
		let r = {
			type: St,
			entry_id: e,
			channel: t
		};
		return n !== void 0 && (r.value = n), this.#t.hass().callWS(r);
	}
	#h(e) {
		let t = this.#d, [n, ...r] = e.issues ?? [], i = "";
		if (n) {
			let e = this.#t.hass()?.localize, a = `component.panel_assistant.issues.${n.translation_key}.title`;
			i = (typeof e == "function" ? e(a, n.placeholders ?? {}) : "") || t.repairOpen, r.length && (i = s(t.moreRepairs, {
				text: i,
				count: r.length
			}));
		} else Ft.has(e.status) ? i = t[`status_${e.status}`] ?? "" : (e.state === "restarting" || String(e.status ?? "").startsWith("restarting_")) && (i = t[`restart_${String(e.status ?? "").replace("restarting_", "")}`] ?? t.restart_reboot);
		return i;
	}
	render() {
		if (N(this.#u("all-overview"), !this.#n), !this.#n) return;
		let e = this.#d;
		for (let [t, n] of [["ov-refresh", "refresh"], ["ov-screen-label", "screen"]]) j(this.#u(t), e[n]);
		for (let [t, , , n] of Dt) j(this.#u(t), e[n]);
		M(this.#u("ov-home"), "title", e.dashboardTitle), j(this.#u("ov-close"), "×"), M(this.#u("ov-close"), "aria-label", e.close), M(this.#u("ov-screen"), "aria-label", e.screen);
		let t = this.#i;
		N(this.#u("ov-empty"), t === null || t.length > 0), j(this.#u("ov-empty"), t === null ? "" : e.empty), this.#_(t ?? [], e);
		let n = this.#u("ov-grid"), r = /* @__PURE__ */ new Set(), i = [];
		for (let n of t ?? []) {
			r.add(n.entry_id);
			let t = this.#a.get(n.entry_id);
			t || (t = new Gt(this, n.entry_id), this.#a.set(n.entry_id, t)), t.update(n, e, this.#h(n)), i.push(t.element);
		}
		for (let [e, t] of this.#a) r.has(e) || (t.dispose(), this.#a.delete(e));
		let a = Array.from(n.children);
		if ((a.length !== i.length || i.some((e, t) => a[t] !== e)) && n.replaceChildren(...i), this.#g(e), this.#o) {
			let e = t?.find((e) => e.entry_id === this.#o.entryId);
			if (!e || !e.preview) this.#v();
			else {
				j(this.#u("ov-dialog-title"), e.title), j(this.#u("ov-dialog-where"), [e.area, e.model].filter(Boolean).join(" · "));
				let t = this.#u("ov-screen");
				e.screen && t.checked !== e.screen.on && (t.checked = e.screen.on), N(t.parentElement ?? t, !e.controls?.includes("screen"));
				for (let [t, n] of Dt) N(this.#u(t), !e.controls?.includes(n));
				this.#o.control = e.preview_control !== !1, M(this.#u("ov-shot"), "class", this.#o.control ? "ov-shot" : "ov-shot view-only");
			}
		}
	}
	#g(e) {
		let t = [
			["dashboard"],
			["identify"],
			["view", "cancel"],
			["rebootNow", "reboot"]
		], n = JSON.stringify(t.map((t) => t.map((t) => e[t])));
		if (this.#l === n) return;
		let r = this.#u("ov-measure"), i = t.map((t) => t.map((t) => K("button", t.startsWith("reboot") ? "pbtn danger" : "pbtn", e[t])));
		r.replaceChildren(...i.flat());
		let a = i.map((e) => Math.max(...e.map((e) => e.getBoundingClientRect?.().width ?? 0)));
		if (a.some((e) => !(e > 0))) return;
		let o = a.reduce((e, t) => e + t, 0) + Ot * (a.length - 1) + kt;
		this.#u("ov-grid").style?.setProperty?.("--ov-min", `${Math.ceil(o)}px`), this.#l = n;
	}
	#_(e, t) {
		let n = this.#u("ov-summary");
		if (!e.length) {
			n.replaceChildren();
			return;
		}
		let r = e.map((e) => Ht(e)[1]), i = (e) => r.filter((t) => t === e).length, a = i("statusOnline") + i("statusConnected"), o = (e, n) => s(t[n === 1 ? `${e}One` : e], { count: n }), c = [[null, o("summaryPanels", e.length)], ["ok", s(t.summaryOnline, { count: a })]];
		i("statusAttention") && c.push(["wait dot", o("summaryAttention", i("statusAttention"))]), i("statusRestarting") && c.push(["run", s(t.summaryRestarting, { count: i("statusRestarting") })]);
		let l = i("statusOffline") + i("statusNotLoaded");
		l && c.push(["bad dot", s(t.summaryOffline, { count: l })]);
		let u = JSON.stringify(c);
		n.dataset.signature !== u && (n.dataset.signature = u, n.replaceChildren(...c.map(([e, t]) => e === null ? K("b", null, t) : K("span", `pr-chip ${e}`, t))));
	}
	open(e, t) {
		zt(e) && (e?.preventDefault?.(), this.#t.openPanel(t));
	}
	openDialog(e) {
		let t = this.#u("ov-dialog");
		this.#o = {
			entryId: e,
			size: null
		}, this.#b(!1), M(this.#u("ov-shot-img"), "src", null), this.render(), typeof t.showModal == "function" && !t.open && t.showModal(), this.#S();
	}
	#v() {
		let e = this.#u("ov-dialog");
		this.#o = null, this.#b(!1), e.open && typeof e.close == "function" && e.close();
	}
	#y(e, t = {}) {
		j(this.#u("ov-shot-status"), s(this.#d[e], t));
	}
	#b(e) {
		this.#s = e, M(this.#u("ov-shot"), "aria-busy", e ? "true" : null);
	}
	#x(e) {
		return typeof e?.data == "string" && (M(this.#u("ov-shot-img"), "src", `data:${e.type === "image/png" ? "image/png" : "application/octet-stream"};base64,${e.data}`), !0);
	}
	async #S(e) {
		let t = this.#o;
		if (!(!t || this.#s)) {
			this.#b(!0), this.#y(e ?? "capturing");
			try {
				let n = await this.#t.hass().callWS({
					type: Ct,
					entry_id: t.entryId
				});
				if (this.#o !== t) return;
				this.#y(this.#x(n) ? e ? `${e}Done` : t.control === !1 ? "viewOnlyHint" : "tapHint" : "shotFailed");
			} catch {
				this.#o === t && this.#y("shotFailed");
			} finally {
				this.#o === t && this.#b(!1);
			}
		}
	}
	async #C(e) {
		let t = this.#o, n = this.#u("ov-shot-img");
		if (!t || t.control === !1 || this.#s || !n.getAttribute("src")) return;
		let r = n.getBoundingClientRect?.(), i = n.naturalWidth, a = n.naturalHeight;
		if (!r || !i || !a || r.width <= 0 || r.height <= 0) return;
		let o = Math.floor((e.clientX - r.left) * i / r.width), s = Math.floor((e.clientY - r.top) * a / r.height);
		if (o < 0 || s < 0 || o >= i || s >= a) return;
		this.#b(!0), this.#y("sendingTap");
		let c = !1;
		try {
			let e = await this.#t.hass().callWS({
				type: Ct,
				entry_id: t.entryId,
				tap: {
					x: o,
					y: s
				}
			});
			if (this.#o !== t) return;
			this.#x(e) ? this.#y("tapDone") : c = !0;
		} catch {
			c = !0;
		} finally {
			this.#o === t && this.#b(!1);
		}
		c && this.#o === t && this.#S("tapUnknown");
	}
	async #w(e) {
		let t = this.#o;
		if (!(!t || this.#s)) {
			this.#y("sending");
			try {
				await this.command(t.entryId, e);
			} catch {
				this.#o === t && this.#y("commandFailed");
				return;
			}
			setTimeout(() => {
				this.#o === t && this.#S("sent");
			}, 700);
		}
	}
}, Gt = class {
	#e;
	#t;
	#n = null;
	#r = {};
	#i = /* @__PURE__ */ new Map();
	#a = /* @__PURE__ */ new Map();
	#o = /* @__PURE__ */ new Map();
	#s = !1;
	#c = null;
	#l = !1;
	#u = "";
	#d = {};
	#f = /* @__PURE__ */ new Set();
	constructor(e, t) {
		this.#e = e, this.#t = t;
		let n = K("section", "card ov-card");
		n.setAttribute("data-entry", t);
		let r = K("h2"), i = this.#m("ov-name"), a = K("span", "pr-chip");
		r.append(i, a);
		let o = K("div", "ov-where"), s = K("div", "ov-hero icon"), c = K("img");
		c.setAttribute("alt", ""), c.setAttribute("loading", "lazy"), c.setAttribute("referrerpolicy", "no-referrer"), c.setAttribute("src", m), c.addEventListener("error", () => {
			c.getAttribute("src") !== m && this.#f.add(c.getAttribute("src")), this.#_();
		}), s.append(c);
		let l = K("div", "ov-band"), u = K("span"), d = K("a");
		d.setAttribute("href", "/config/repairs"), l.append(u, d);
		let f = K("div", "ov-info"), p = {};
		for (let e of [
			"app",
			"address",
			"up"
		]) {
			let t = this.#m(void 0, e === "app" ? (e) => this.#p(e) : null), n = K("span", "ov-k"), r = K("span", "ov-v"), i = K("span", "ov-go", "›");
			i.setAttribute("aria-hidden", "true");
			let a = K("span"), o = K("small");
			r.append(a, o), t.append(n, r, i), f.append(t), p[e] = {
				row: t,
				k: n,
				v: a,
				note: o
			};
		}
		let h = K("div", "ov-diag"), g = {};
		for (let [e] of At) {
			let t = this.#m(), n = K("span", "ov-k"), r = K("span", "ov-v"), i = K("span"), a = K("small");
			r.append(i, a), t.append(n, r), h.append(t), g[e] = {
				k: n,
				v: r,
				number: i,
				unit: a
			};
		}
		let _ = K("div", "ov-ctl"), v = K("div", "ov-screen"), y = K("span"), b = K("label", "ov-switch"), x = K("input");
		x.setAttribute("type", "checkbox"), b.append(x, K("span", "toggle"));
		let S = K("input");
		S.setAttribute("type", "range"), S.setAttribute("min", "1"), S.setAttribute("max", "100");
		let C = K("span", "ov-pct");
		v.append(y, b, S, C), x.addEventListener("change", (e) => this.screen(!!(e?.target?.checked ?? x.checked))), S.addEventListener("input", (e) => {
			this.#s = !0, j(C, `${Number(e?.target?.value ?? S.value)}%`);
		}), S.addEventListener("change", (e) => {
			this.#s = !1, this.#x(Number(e?.target?.value ?? S.value));
		});
		let w = K("div", "ov-btns"), T = K("button", "pbtn");
		T.setAttribute("type", "button"), T.addEventListener("click", () => this.#b());
		for (let e of wt) {
			let t = K("button", e === "reboot" ? "pbtn danger ov-reboot" : "pbtn");
			t.setAttribute("type", "button"), t.setAttribute("data-control", e), t.addEventListener("click", () => this.#y(e)), this.#i.set(e, t);
		}
		let E = K("p", "ov-why"), D = K("p", "ov-error"), O = K("span", "ov-live");
		O.setAttribute("role", "status"), _.append(v, w, E, D, O);
		let k = K("div", "ov-top"), A = K("div");
		A.append(o, f), k.append(s, A), n.append(r, l, k, h, _), this.element = n, this.#r = {
			name: i,
			chip: a,
			where: o,
			hero: s,
			picture: c,
			band: l,
			bandText: u,
			fix: d,
			rows: p,
			cells: g,
			screen: v,
			screenLabel: y,
			toggle: x,
			range: S,
			pct: C,
			buttons: w,
			cancel: T,
			why: E,
			error: D,
			live: O
		};
	}
	#p(e) {
		let t = this.#n?.update;
		return !t?.available || typeof t.entity_id != "string" || !zt(e) ? !1 : (e.preventDefault?.(), this.element.dispatchEvent(new CustomEvent("hass-more-info", {
			bubbles: !0,
			composed: !0,
			detail: { entityId: t.entity_id }
		})), !0);
	}
	#m(e, t = null) {
		let n = K("a", e);
		return n.setAttribute("href", It(this.#t)), n.addEventListener("click", (e) => {
			t?.(e) || this.#e.open(e, this.#t);
		}), n;
	}
	dispose() {
		for (let e of this.#o.values()) clearTimeout(e);
		this.#o.clear();
	}
	#h(e, t, n) {
		clearTimeout(this.#o.get(e)), this.#o.set(e, setTimeout(() => {
			this.#o.delete(e), t();
		}, n));
	}
	update(e, t, n) {
		this.#n = e, this.#d = t;
		let r = this.#r;
		j(r.name, e.title);
		let [i, a] = Ht(e);
		M(r.chip, "class", `pr-chip ${i}`), j(r.chip, t[a]), j(r.where, [e.area, e.model].filter(Boolean).join(" · ")), N(r.where, !e.area && !e.model);
		let o = (e) => typeof e == "string" && !this.#f.has(e) ? e : null, c = this.#e.dark, l = (c ? o(e.icon_dark) : null) ?? o(e.icon) ?? (c ? o(e.hero_dark) : null) ?? o(e.hero);
		M(r.picture, "src", l ?? m), M(r.hero, "class", l ? "ov-hero" : "ov-hero icon"), N(r.band, !n), j(r.bandText, n), j(r.fix, t.fix), N(r.fix, !e.issues?.length);
		let u = [e.version, e.version_code].filter((e) => e != null && e !== "").join(" · ");
		j(r.rows.app.k, t.app), j(r.rows.app.v, u || "—");
		let d = e.update?.available && e.update.latest ? s(t.update, { version: e.update.latest }) : "";
		j(r.rows.app.note, d), M(r.rows.app.row, "title", d && e.update.entity_id ? t.updateOpen : null), N(r.rows.app.note, !d);
		for (let e of ["address", "up"]) N(r.rows[e].note, !0);
		j(r.rows.address.k, t.address), j(r.rows.address.v, e.address ?? "—");
		let f = e.state === "offline" || e.state === "not_loaded", p = e.readings?.diag_boot?.value;
		j(r.rows.up.k, f ? t.lastSeen : t.up), j(r.rows.up.v, f ? e.last_seen ? s(t.ago, { time: Bt(e.last_seen) }) : "—" : p ? Bt(p) : "—");
		for (let [n, i] of At) {
			let a = f ? null : e.readings?.[n], o = Vt(a), s = o === null || !a.unit || a.unit === "%" ? "" : a.unit;
			j(r.cells[n].k, t[i]), j(r.cells[n].number, o === null ? "—" : o.slice(0, o.length - (s ? s.length + 1 : 0))), j(r.cells[n].unit, s), N(r.cells[n].unit, !s), M(r.cells[n].v, "class", o === null ? "ov-v none" : "ov-v");
		}
		this.#g(e, t);
	}
	#g(e, t) {
		let n = this.#r, r = new Set(e.controls ?? []), i = e.state === "online" && e.preview !== !1, a = i && r.has("screen");
		if (N(n.screen, !a), j(n.screenLabel, t.screen), M(n.toggle, "aria-label", t.screen), M(n.range, "aria-label", t.brightness), a) {
			let r = !!e.screen?.on;
			n.toggle.checked !== r && !this.#c && (n.toggle.checked = r);
			let i = e.screen?.brightness, a = Number.isInteger(i) ? Math.max(1, Math.round(i * 100 / 255)) : null;
			this.#c && (a === this.#c.percent || Date.now() > this.#c.until) && (this.#c = null);
			let o = this.#c?.percent ?? a;
			!this.#s && o !== null && String(n.range.value) !== String(o) && (n.range.value = String(o));
			let s = this.#c?.on ?? r;
			P(n.range, !s || o === null), this.#s || j(n.pct, s ? o === null ? "" : `${o}%` : t.off);
		}
		let o = [], s = "";
		for (let a of wt) {
			let c = this.#i.get(a);
			if (!(i && (a === "view" ? e.preview === !0 : r.has(a)))) continue;
			let l = this.#a.get(a);
			if (a === "reboot") j(c, this.#l ? t.rebootNow : t.reboot), M(c, "class", this.#l ? "pbtn danger confirm ov-reboot" : "pbtn danger ov-reboot");
			else if (a === "view") {
				if (this.#l) {
					j(n.cancel, t.cancel), o.push(n.cancel);
					continue;
				}
				j(c, e.preview_control === !1 ? t.viewOnly : t.view);
			} else {
				let [e, n, r] = Tt[a], i = a === "identify" && l === "done" ? "busy" : l;
				j(c, t[e]), a === "dashboard" && M(c, "title", t.dashboardTitle), M(c, "class", i ? `pbtn ${i}` : "pbtn"), M(c, "aria-busy", i === "busy" ? "true" : null), l === "busy" ? s = t[n] : l === "done" && (s = t[r]);
			}
			P(c, l === "busy"), o.push(c);
		}
		j(n.live, s);
		let c = Array.from(n.buttons.children);
		(c.length !== o.length || o.some((e, t) => c[t] !== e)) && n.buttons.replaceChildren(...o), N(n.buttons, o.length === 0);
		let l = i ? "" : e.state === "restarting" ? t.whyRestarting : e.state === "online" ? t.whyNoSession : t.whyOffline;
		j(n.why, l), N(n.why, !l), j(n.error, this.#u), N(n.error, !this.#u);
	}
	#_() {
		this.#n && this.update(this.#n, this.#d, this.#r.bandText.textContent);
	}
	async #v(e, t, n) {
		this.#u = "", this.#a.set(e, "busy"), this.#_();
		try {
			await this.#e.command(this.#t, t, n), this.#a.set(e, "done");
		} catch {
			this.#a.set(e, "fail"), this.#u = s(this.#d.failed, { panel: this.#n?.title ?? "" });
		}
		this.#_();
		let r = e === "identify" && this.#a.get(e) === "done" ? Nt : jt;
		this.#h(e, () => {
			this.#a.delete(e), e !== "screen" && (this.#u = ""), this.#_();
		}, r);
	}
	#y(e) {
		if (e === "view") this.#e.openDialog(this.#t);
		else if (e === "reboot") {
			if (!this.#l) {
				this.#l = !0, this.#h("confirm", () => {
					this.#l = !1, this.#_();
				}, Mt), this.#_();
				return;
			}
			this.#b(), this.#v("reboot", "reboot");
		} else this.#a.get(e) !== "busy" && this.#v(e, Et[e] ?? e);
	}
	#b() {
		this.#l = !1, clearTimeout(this.#o.get("confirm")), this.#_();
	}
	screen(e) {
		this.#c = {
			on: e,
			percent: this.#c?.percent ?? null,
			until: Date.now() + Pt
		}, this.#v("screen", "screen", { on: e });
	}
	#x(e) {
		let t = Math.max(1, Math.min(100, Math.round(e)));
		this.#c = {
			on: !0,
			percent: t,
			until: Date.now() + Pt
		}, this.#v("screen", "screen", {
			on: !0,
			brightness: Math.max(1, Math.round(t * 255 / 100))
		});
	}
}, Kt = /* @__PURE__ */ new WeakMap(), qt = 120, Jt = (e) => !!e?.classList?.contains?.("card");
function Yt(e) {
	let t = [...e.children].filter((e) => Jt(e) && e.style.display !== "none");
	for (let e of t) e.style.position = "", e.style.top = "";
	if (t.length < 2) return;
	let n = /* @__PURE__ */ new Map();
	for (let e of t) {
		let t = e.getBoundingClientRect();
		if (!(t.width > 0 || t.height > 0)) continue;
		let r = Math.round(t.left), i = n.get(r) ?? {
			top: t.top,
			cards: []
		};
		i.top = Math.min(i.top, t.top), i.cards.push(e), n.set(r, i);
	}
	if (n.size < 2) return;
	let r = Math.min(...[...n.values()].map((e) => e.top));
	for (let e of n.values()) {
		let t = e.top - r;
		if (!(t <= .5)) for (let n of e.cards) n.style.position = "relative", n.style.top = `${-t}px`;
	}
}
function Xt(e) {
	if (!e?.children) return null;
	if (Kt.has(e)) return Kt.get(e);
	let t = globalThis.requestAnimationFrame?.bind(globalThis) ?? ((e) => setTimeout(e, 0)), n = null, r = !1, i = () => {
		n !== null && (clearTimeout(n), n = null), !r && (r = !0, t(() => {
			r = !1, Yt(e), n = setTimeout(() => {
				n = null, Yt(e);
			}, qt);
		}));
	};
	Kt.set(e, i);
	let a = typeof globalThis.ResizeObserver == "function" ? new globalThis.ResizeObserver(i) : null;
	if (a) {
		a.observe(e);
		for (let t of e.children) Jt(t) && a.observe(t);
	}
	return typeof globalThis.MutationObserver == "function" && new globalThis.MutationObserver((e) => {
		for (let t of e) {
			if (!a) break;
			for (let e of t.addedNodes) Jt(e) && a.observe(e);
			for (let e of t.removedNodes) Jt(e) && a.unobserve(e);
		}
		i();
	}).observe(e, { childList: !0 }), globalThis.document?.fonts?.ready?.then?.(i), i(), i;
}
// src/tab-bar.mjs
function Zt({ bar: e, nav: t, burger: n, doc: r }) {
	let i = (t) => e.classList.contains(t);
	function a(t) {
		e.classList.toggle("nav-open", !!t), n.setAttribute("aria-expanded", t ? "true" : "false");
	}
	function o() {
		if (!e.getClientRects().length) return !1;
		e.classList.remove("nav-collapsed"), t.classList.add("nav-measure");
		let n = t.scrollWidth > t.clientWidth + 1;
		return t.classList.remove("nav-measure"), e.classList.toggle("nav-collapsed", n), n || a(!1), !0;
	}
	return n.setAttribute("aria-expanded", "false"), n.setAttribute("aria-controls", t.getAttribute("id")), n.addEventListener("click", (e) => {
		e.stopPropagation(), a(!i("nav-open"));
	}), r.addEventListener("click", () => {
		i("nav-open") && a(!1);
	}), r.addEventListener("keydown", (e) => {
		e.key === "Escape" && i("nav-open") && (a(!1), n.focus());
	}), {
		fit: o,
		setOpen: a
	};
}
var Qt = Object.freeze([
	"overview",
	"settings",
	"entities",
	"profiles",
	"backups",
	"logs"
]), $t = "overview", en = 5e3, tn = 1e3, nn = 40, rn = [
	2,
	3,
	4,
	5,
	6,
	7
], an = {
	2: "V",
	3: "D",
	4: "I",
	5: "W",
	6: "E",
	7: "F"
}, on = {
	2: "levelVerbose",
	3: "levelDebug",
	4: "levelInfo",
	5: "levelWarning",
	6: "levelError",
	7: "levelFatal"
}, sn = /* @__PURE__ */ new Set([
	"udp",
	"tcp",
	"http"
]), cn = {
	log_host_required: "errorHost",
	log_sink_unavailable: "errorSaved",
	log_destination_invalid: "errorInvalid"
}, ln = {
	panel_unavailable: "gestureErrorPanel",
	gesture_reset_refused: "gestureErrorRefused"
}, un = 20, dn = (e) => `/panel-assistant/all/${e}`, fn = `
  .all{flex:1;min-height:0;overflow:auto;box-sizing:border-box;padding:0 max(clamp(8px,50vw - 409px,20px),calc(50% - 930px)) clamp(8px,50% - 409px,20px);background:var(--bg);color:var(--text);font-family:system-ui,-apple-system,sans-serif;${p}}
  /* The app's page padding above the bar is outside its scroller, so the stuck bar meets the frame's top edge;
     here the bar carries it as a margin for the same reason (a sticky bar stops at the scroller's padding). */
  .all>.topbar{margin-top:clamp(8px,50% - 409px,20px)}
  /* Follow holds the reading position itself, measured from the rows' offsets within the list. */
  .all .logview{position:relative;overflow-anchor:none}
  .all button{min-width:0;min-height:0}
  .all select{min-height:0;flex:initial}

  .all #all-profiles .note,.all #all-profiles pre{overflow-wrap:anywhere}
  /* Profiles tab (2026-11 redesign): the order of work runs down the page. A numbered step sits before
     its card title; Check and Send share a row on a laptop and stack on a phone. */
  .all #all-profiles>.card,.all #all-profiles>.pr-warning{margin:0 0 18px}
  .all .pr-step::before{content:attr(data-step)}
  .all .pr-step{display:inline-grid;place-items:center;width:1.35em;height:1.35em;margin-right:6px;border-radius:50%;background:var(--primary);color:var(--primary-text);font-size:.78em;letter-spacing:0;vertical-align:.1em}
  .all .pr-warning{background:var(--setup-bg);color:var(--setup-fg);border-radius:10px;padding:10px 14px}
  .all .pr-quiet{color:var(--dim);font-size:.82rem;margin:4px 0}
  .all #pr-panels-section>summary .pill{font-weight:400;text-transform:none;letter-spacing:0}
  .all .pr-attention{color:var(--fg-warn);font-weight:600}
  /* A menu and the button beside it share the label's text baseline, not the row's centre line. */
  .all #all-profiles .frow-field>.fctl{align-items:baseline}
  /* Your panels: one grid per row, with the same column widths in every row so the menus line up. */
  .all .pr-prow{display:grid;grid-template-columns:minmax(9em,1fr) minmax(14em,1.6fr) 19em;gap:4px 16px;align-items:baseline;padding:10px 0;border-top:1px solid var(--config-divider)}
  .all .pr-prow-head{border-top:0;padding:0 0 4px;margin-top:10px;font-size:.75rem;color:var(--dim);text-transform:uppercase;letter-spacing:.04em}
  .all .pr-prow-head>:last-child,.all .pr-pstate{justify-self:end;text-align:right}
  .all .pr-pname{font-weight:600;min-width:0;overflow-wrap:anywhere}
  .all .pr-pname small{display:block;font-weight:400;color:var(--dim);font-size:.78rem}
  .all .pr-pchoice{min-width:0}
  .all .pr-pchoice select{max-width:100%}
  .all .pr-pstate{display:flex;gap:10px;align-items:center;justify-content:flex-end}
  .all .pr-pstate small{display:block;color:var(--dim);font-size:.75rem;margin-top:2px}
  .all .pr-chip{display:inline-block;font-size:.72rem;line-height:1.3;padding:1px 7px;border-radius:10px;border:1px solid var(--border-strong);color:var(--text-soft);white-space:nowrap}
  .all .pr-chip.ok{color:var(--fg-ok);border-color:currentColor}
  .all .pr-chip.wait{color:var(--fg-warn);border-color:currentColor}
  .all .pr-chip.bad{color:var(--fg-bad);border-color:currentColor}
  .all .pr-chip.run{background:var(--primary);border-color:var(--primary);color:var(--primary-text)}
  /* Viewport queries, not a container: a container would hold the full-window editor inside it. */
  @media (max-width:760px){
    .all .pr-prow{grid-template-columns:minmax(0,1fr) auto}
    .all .pr-prow-head{display:none}
    .all .pr-pchoice{grid-column:1 / -1;grid-row:2}
    .all .pr-pchoice select{width:100%}
  }
  /* Edit: the editor keeps the height its bar was dragged to; over the whole window it fills it. */
  .all .pr-editor-head{display:flex;justify-content:space-between;align-items:baseline;gap:8px;flex-wrap:wrap;margin:10px 0 6px;font-size:.82rem;color:var(--dim)}
  .all .pr-editor-frame{border:1px solid var(--border);border-bottom:0;border-radius:8px 8px 0 0;overflow:hidden}
  .all .pr-editor-frame .profile-editor,.all .pr-editor-frame .profile-source-fallback{height:100%;min-height:0}
  .all .pr-grip{display:flex;flex-direction:column;align-items:center;gap:3px;font-size:.72rem;color:var(--dim);border:1px solid var(--border);border-radius:0 0 8px 8px;padding:4px 0 5px;cursor:ns-resize;user-select:none;touch-action:none;background:var(--input-bg)}
  .all .pr-grip-bar{width:40px;height:4px;border-radius:2px;background:var(--border-strong)}
  .all .pr-grip:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
  .all .pr-edit-foot{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:baseline;justify-content:space-between;margin-top:10px}
  .all .pr-edit-foot .note{margin:0}
  .all .pr-full{position:fixed;inset:0;z-index:20;background:var(--bg);display:grid;grid-template-columns:minmax(0,1fr);grid-template-rows:auto minmax(0,1fr);gap:10px;padding:12px max(16px,env(safe-area-inset-right,0px)) 12px max(16px,env(safe-area-inset-left,0px))}
  .all .pr-full[hidden]{display:none}
  .all .pr-full:focus{outline:none}
  .all .pr-full-bar{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:baseline}
  .all .pr-full-bar b{margin-right:auto}
  .all .pr-full-home{min-height:0;min-width:0}
  .all .pr-editor-frame.pr-editor-full{height:100%!important;border-bottom:1px solid var(--border);border-radius:8px}
  /* Check: problems, then the changes against what the panel runs. */
  .all .pr-result{display:grid;gap:10px}
  /* Send: buttons and their descriptions top-aligned, descriptions sharing one left edge. */
  .all .pr-send{display:grid;grid-template-columns:fit-content(45%) minmax(0,1fr);column-gap:14px;align-items:start}
  .all .pr-send .pbtn{white-space:normal;height:auto;min-height:32px;text-align:left}
  /* The type menu takes a line of its own under its button and help, across the card, so a long type name is not cut. */
  .all .pr-send-row>.pr-type-pick{grid-column:1/-1;border-top:0;padding-top:0}
  /* A menu sizes itself to its longest choice; at 100% of its cell it takes the column's width instead of setting it. */
  .all .pr-type-pick select{width:100%;min-width:0}
  .all .pr-send-row{display:contents}
  .all .pr-send-row>*{padding:10px 0;border-top:1px solid var(--config-divider)}
  .all .pr-send-row:first-child>*{border-top:0;padding-top:0}
  .all .pr-send-row p{margin:0;font-size:.85rem;color:var(--text-soft);line-height:1.4}
  @media (max-width:560px){.all .pr-send{grid-template-columns:minmax(0,1fr)}.all .pr-send-row>p{border-top:0;padding-top:0}}
  /* Panel tools: one line per listed profile, its own button at the end. */
  .all .pr-irow{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 12px;align-items:center;padding:8px 0;border-top:1px solid var(--config-divider)}
  .all .pr-irow:first-child{border-top:0}
  .all .pr-iname{font-weight:600}
  .all .pr-irow small{grid-column:1;color:var(--dim);font-size:.78rem;overflow-wrap:anywhere}
  .all .pr-irow>.pbtn{grid-column:2;grid-row:1 / span 2}
  /* The entity table here shows two periods where the panel's own shows three, so on a wide table its
     figure columns are narrower and the name and the reason take the room. Narrow tables keep the shared widths. */
  @container entitytable (width > 710px){.all .entity-table .col-access{width:120px}.all .entity-table .col-rate{width:140px}.all .entity-table .col-reason{width:175px}.all .entity-table td.col-reason{white-space:normal}}
  .all .entity-table .entity-name{display:block;overflow:hidden;text-overflow:ellipsis}
  /* The shared table drops its Last read column at 1126 px and below; the same fact then sits under the id. */
  .all .entity-table .entity-last{display:none;margin-top:2px;color:var(--dim);font-size:.8em;overflow:hidden;text-overflow:ellipsis}
  @container entitytable (width <= 1126px){.all .entity-table .entity-last{display:block}}
  /* A dormant exclusion's explanation and its button are read in full, never clipped to the cell. */
  .all .entity-table td.col-entity .fact-line{display:block;white-space:normal}
  .all .entity-table td.col-override{white-space:normal}
  .all .entity-table td.col-override .pbtn{margin-top:6px;white-space:normal}
  /* The Configure page's Descriptions switch and its rule, from the app's info.css (not yet in a shared
     component region): with it off, each row's .fsum description is hidden. */
  .all .cfg-tools{display:flex;flex-wrap:wrap;gap:10px 14px;align-items:center;margin:0 0 14px}
  .all .cfg-desc-switch{display:inline-flex;flex-direction:row;white-space:nowrap;margin:0;align-items:center;gap:8px;font-size:.88rem;color:var(--text);cursor:pointer}
  .all .cfg-desc-switch input{position:absolute;opacity:0;width:0;height:0;margin:0}
  .all .cfg-nosum .fsum{display:none}
  /* Gestures: one menu per row, cut short with an ellipsis like the app's .pkgsel; a long choice is shown
     in full under the label; a panel that differs says so in a status line with the shared pill. */
  .all .frow select.pkgsel{min-width:0;max-width:100%;text-overflow:ellipsis}
  .all #gesture-rows select.pkgsel{width:170px;flex:0 1 auto}
  .all #gesture-rows>.frow:first-child{border-top:0}
  .all .gesture-full{color:var(--text-soft)}
  .all .cfg-row-message .pill{margin-right:6px;vertical-align:baseline}
  .all .linkbtn{font:inherit;color:var(--accent2);background:none;border:0;padding:0;cursor:pointer;text-decoration:underline;text-underline-offset:2px}
${Lt}`, pn = `<section id="all" class="all" hidden>
  <div class="topbar" id="all-topbar"><button id="all-menu" class="navburger pbtn"></button><div class="nav" id="all-tabs"><a id="tab-overview"></a><a id="tab-settings"></a><a id="tab-entities"></a><a id="tab-profiles"></a><a id="tab-backups"></a><a id="tab-logs"></a></div></div>
  ${Rt}
  <div id="all-settings" hidden>
    <div class="cfg-tools"><label class="cfg-desc-switch" for="all-desc"><input id="all-desc" type="checkbox"><span class="toggle"></span><span id="label-all-desc"></span></label></div>
    <div id="all-settings-cards" class="cards">
    <!-- First: after the log card, WebKit's column balancing set it 18px lower than the log card. -->
    <section class="card" id="search-card"><h2 id="search-card-title"></h2>
      <div class="frow frow-compact"><div class="flabel"><span><label for="search-on" id="label-search"></label></span><small id="desc-search" class="fsum"></small></div><label class="fctl"><input id="search-on" type="checkbox"><span class="toggle"></span></label></div>
      <div id="row-search-result" class="frow" hidden><p id="search-result" class="flabel muted" role="status" aria-live="polite"></p></div>
    </section>
    <section class="card" id="gesture-card" hidden><h2 id="gesture-card-title"></h2>
      <div id="gesture-rows"></div>
      <div id="row-gesture-result" class="frow" hidden><p id="gesture-result" class="flabel muted" role="status" aria-live="polite"></p></div>
    </section>
    <section class="card" id="log-card"><h2 id="log-card-title"></h2>
      <div class="frow"><div class="flabel"><span><span class="flabel-tail"><span id="label-destination"></span><button class="info-btn" id="log-help-button" type="button" aria-expanded="false" aria-controls="log-help"></button></span></span><small id="desc-destination" class="fsum"></small></div><div class="fctl"><select id="log-destination" aria-labelledby="label-destination"></select></div></div>
      <div class="frow" id="row-host"><div class="flabel"><span><label for="log-host" id="label-host"></label></span><small id="desc-host" class="fsum"></small></div><div class="fctl"><input id="log-host" type="text" size="1" autocomplete="off" spellcheck="false"></div></div>
      <div class="frow" id="row-port"><div class="flabel"><span><label for="log-port" id="label-port"></label></span><small id="desc-port" class="fsum"></small></div><div class="fctl"><input id="log-port" type="number" min="1" max="65535"></div></div>
      <div class="frow frow-compact" id="row-also"><div class="flabel"><span><label for="log-also" id="label-also"></label></span><small id="desc-also" class="fsum"></small></div><label class="fctl" id="also-switch"><input id="log-also" type="checkbox"><span class="toggle"></span></label></div>
      <div class="frow"><div class="flabel"><span><label for="log-app-level" id="label-app"></label></span><small id="desc-app" class="fsum"></small></div><div class="fctl"><select id="log-app-level"></select></div></div>
      <div class="frow"><div class="flabel"><span><label for="log-system-level" id="label-system"></label></span><small id="desc-system" class="fsum"></small></div><div class="fctl"><select id="log-system-level"></select></div></div>
      <div id="row-result" class="frow" hidden><p id="log-result" class="flabel muted" role="status" aria-live="polite"></p></div>
    </section>
    </div>
    <div class="cfg-help" id="log-help" role="dialog" aria-labelledby="log-help-title"><div class="cfg-help-head"><b id="log-help-title"></b><button class="cfg-help-close" id="log-help-close" type="button"></button></div><div class="cfg-help-body"><p id="log-card-help"></p></div></div>
    <div class="cfg-help" id="gesture-help" role="dialog" aria-labelledby="gesture-help-title"><div class="cfg-help-head"><b id="gesture-help-title"></b><button class="cfg-help-close" id="gesture-help-close" type="button"></button></div><div class="cfg-help-body"><p id="gesture-help-text"></p><p id="gesture-help-ha"></p></div></div>
  </div>
  ${Oe}
  ${ve}
  <div id="all-logs" hidden>
    <p id="logs-note" class="notice" hidden><span id="logs-note-text" class="notice-text"></span> <span class="notice-action"><a id="logs-note-link"></a></span></p>
    <section class="card"><h2 id="logs-title"></h2>
      <div class="log-toolbar log-toolbar-even">
        <label class="log-source"><span id="label-filter-panel" class="muted"></span><select id="log-panel"></select></label>
        <label class="log-source"><span id="label-filter-source" class="muted"></span><select id="log-source"></select></label>
        <label class="log-source"><span id="label-filter-priority" class="muted"></span><select id="log-priority"></select></label>
        <input id="log-filter" class="log-filter" type="search" autocomplete="off" spellcheck="false">
        <span class="log-actions"><label class="log-follow"><input id="log-follow" type="checkbox"><span id="label-follow"></span></label><button id="log-pause" class="pbtn" type="button"></button><button id="log-clear" class="pbtn" type="button"></button></span>
      </div>
      <div id="log-list" class="logview" role="log"></div>
      <p id="logs-empty" class="muted" hidden></p>
      <p id="logs-hint" class="note note-measure"></p>
    </section>
  </div>
  ${$e}
</section>`, mn = {
	"tab-overview": "tabOverview",
	"tab-settings": "tabSettings",
	"tab-entities": "tabEntities",
	"tab-profiles": "tabProfiles",
	"tab-backups": "tabBackups",
	"tab-logs": "tabLogs",
	"logs-title": "tabLogs",
	"log-card-title": "logsCard",
	"log-card-help": "logsCardHelp",
	"label-destination": "destination",
	"label-host": "host",
	"label-port": "port",
	"label-also": "alsoHomeAssistant",
	"label-app": "appLevel",
	"label-system": "systemLevel",
	"log-help-title": "logsCard",
	"desc-destination": "descDestination",
	"desc-host": "descHost",
	"desc-port": "descPort",
	"desc-also": "descAlso",
	"desc-app": "descAppLevel",
	"desc-system": "descSystemLevel",
	"logs-note-link": "openSettings",
	"label-filter-panel": "filterPanel",
	"label-filter-source": "filterSource",
	"label-filter-priority": "filterPriority",
	"logs-hint": "logsHint",
	"logs-empty": "logsEmpty",
	"log-clear": "clear",
	"label-follow": "follow",
	"search-card-title": "searchCard",
	"label-search": "searchLabel",
	"desc-search": "descSearch",
	"label-all-desc": "descriptions",
	"gesture-card-title": "gesturesCard",
	"gesture-help-ha": "gestureHelpHa"
};
function hn(e, t) {
	let n = document.createElement("option");
	return n.value = e, n.textContent = t, n;
}
function gn(e, t) {
	let n = e.value;
	e.replaceChildren();
	for (let [n, r] of t) e.append(hn(n, r));
	e.value = n;
}
function q(e, t) {
	let n = String(t).replace(/[_:]([a-z])/g, (e, t) => t.toUpperCase());
	return `gesture${e}${n.charAt(0).toUpperCase()}${n.slice(1)}`;
}
function J(e, t = {}, n = null) {
	let r = document.createElement(e);
	for (let [e, n] of Object.entries(t)) r.setAttribute(e, n);
	return n !== null && (r.textContent = n), r;
}
function _n(e) {
	return Array.isArray(e?.triggers) && !!e.bindings && typeof e.bindings == "object" && Array.isArray(e.menu) && !!e.differs && typeof e.differs == "object";
}
function vn(e, t, n) {
	if (M(e, "class", n ? "cfg-help open" : "cfg-help"), t?.setAttribute("aria-expanded", String(n)), !n || !t || (globalThis.innerWidth ?? 0) <= 600 || typeof t.getBoundingClientRect != "function") return;
	let r = t.getBoundingClientRect();
	e.style.left = `${Math.max(16, Math.min(r.left, (globalThis.innerWidth ?? 0) - e.offsetWidth - 16))}px`, e.style.top = `${r.bottom + 6}px`;
}
function yn(e, t = 2) {
	return String(e).padStart(t, "0");
}
function bn(e) {
	let t = new Date(e);
	return Number.isNaN(t.getTime()) ? String(e ?? "") : `${t.getFullYear()}-${yn(t.getMonth() + 1)}-${yn(t.getDate())} ${yn(t.getHours())}:${yn(t.getMinutes())}:${yn(t.getSeconds())}.${yn(t.getMilliseconds(), 3)}`;
}
function xn(e) {
	return e && typeof e.entry_id == "string" && typeof e.panel == "string" && typeof e.timestamp == "string" && (e.source === "app" || e.source === "system") && rn.includes(e.priority) && typeof e.tag == "string" && typeof e.message == "string" && Number.isInteger(e.pid);
}
function Sn(e, t, n = !1) {
	let r = n ? 0 : e.reduce((e, t) => Math.max(e, t.order), 0), i = (Array.isArray(t) ? t : []).filter(xn).map((e) => ({
		...e,
		time: Date.parse(e.timestamp) || 0,
		order: ++r
	}));
	return [...n ? [] : e, ...i].sort((e, t) => t.time - e.time || t.order - e.order).slice(0, en);
}
function Cn(e) {
	return e.source === "app" && (e.tag === "webview/console" || e.tag === "chromium" && e.message.startsWith("[INFO:CONSOLE"));
}
function wn(e, t) {
	return t ? t === "console" ? Cn(e) : e.source === t && !(t === "app" && Cn(e)) : !0;
}
function Tn(e, { panel: t = "", source: n = "", priority: r = 2, text: i = "" } = {}) {
	let a = i.trim().toLowerCase();
	return e.filter((e) => (!t || e.entry_id === t) && wn(e, n) && e.priority >= r && (!a || [
		e.panel,
		e.tag,
		e.message
	].some((e) => e.toLowerCase().includes(a))));
}
var En = class {
	#e;
	#t;
	#n;
	#r = $t;
	#i = !1;
	#a;
	#o = null;
	#s = !1;
	#c = !1;
	#l = !1;
	#u = null;
	#d = [];
	#f = null;
	#p = {
		panel: "",
		source: "",
		priority: 2,
		text: ""
	};
	#m = !0;
	#h = null;
	#g = null;
	#_ = null;
	#v = null;
	#y = 0;
	#b = null;
	#x = "";
	#S = 0;
	#C;
	#w;
	#T = null;
	#E;
	#D = null;
	#O = null;
	#k = !1;
	#A = null;
	#j = null;
	#M = 0;
	#N = 0;
	#P = /* @__PURE__ */ new Set();
	#F = /* @__PURE__ */ new Map();
	#I = /* @__PURE__ */ new Map();
	#L = !1;
	#R = null;
	#z = null;
	#B = null;
	#V = null;
	#H = (e) => this.#t.querySelector(`#${e}`);
	constructor(e, t) {
		this.#t = e, this.#n = t, this.#a = new Wt(e, {
			hass: () => t.hass(),
			openPanel: (e) => t.openPanel(e)
		}), this.#C = new bt(e, t), this.#e = new We(e, t), this.#w = new De(e, t);
		for (let t of e.querySelectorAll?.(".cards") ?? []) Xt(t);
		for (let e of Qt) {
			let t = this.#H(`tab-${e}`);
			t.setAttribute("href", dn(e)), t.addEventListener("click", (t) => this.#W(t, e));
		}
		this.#E = Zt({
			bar: this.#H("all-topbar"),
			nav: this.#H("all-tabs"),
			burger: this.#H("all-menu"),
			doc: document
		});
		let n;
		window.addEventListener("resize", () => {
			clearTimeout(n), n = setTimeout(() => {
				this.#i && this.#E.fit();
			}, 120);
		});
		let r = this.#H("logs-note-link");
		r.setAttribute("href", dn("settings")), r.addEventListener("click", (e) => this.#W(e, "settings"));
		let i = this.#H("log-help"), a = this.#H("log-help-button");
		a.addEventListener("click", () => vn(i, a, a.getAttribute("aria-expanded") !== "true")), this.#H("log-help-close").addEventListener("click", () => vn(i, a, !1)), i.addEventListener("keydown", (e) => {
			e?.key === "Escape" && vn(i, a, !1);
		}), this.#H("gesture-help-close").addEventListener("click", () => this.#Z(null)), this.#H("gesture-help").addEventListener("keydown", (e) => {
			e?.key === "Escape" && this.#Z(null);
		});
		let o = this.#H("all-desc");
		o.checked = t.descriptions?.() !== !1, o.addEventListener("change", () => {
			t.setDescriptions?.(o.checked === !0), this.render();
		});
		for (let e of [
			"log-destination",
			"log-host",
			"log-port",
			"log-also",
			"log-app-level",
			"log-system-level"
		]) {
			let t = this.#H(e);
			t.addEventListener("input", () => {
				this.#s = !0, this.#S++;
			}), t.addEventListener("change", () => {
				this.#s = !0, this.#S++, this.#oe();
			});
		}
		this.#H("search-on").addEventListener("change", () => this.#se()), this.#H("log-filter").addEventListener("input", (e) => {
			this.#p.text = String(e?.target?.value ?? this.#H("log-filter").value ?? ""), this.render();
		});
		let s = this.#H("log-follow");
		s.checked = !0, s.addEventListener("change", () => {
			this.#m = s.checked === !0, this.#m && this.#le(0);
		}), this.#H("log-list").addEventListener("scroll", () => {
			let e = this.#H("log-list").scrollTop, t = this.#h;
			if (this.#h = null, e === t) return;
			let n = e < nn;
			n !== this.#m && (this.#m = n, s.checked = n);
		}), this.#H("log-pause").addEventListener("click", () => {
			this.#_ = this.#_ ? null : this.#d, this.render();
		}), this.#H("log-clear").addEventListener("click", () => {
			this.#b = this.#y, this.#d = [], this.#_ &&= [], this.render();
		});
		for (let [e, t] of [
			["log-panel", "panel"],
			["log-source", "source"],
			["log-priority", "priority"]
		]) this.#H(e).addEventListener("change", (n) => {
			let r = n?.target?.value ?? this.#H(e).value;
			this.#p[t] = t === "priority" ? Number(r) || 2 : r, this.render();
		});
	}
	get #U() {
		return o("allPanels", this.#n.hass()?.language);
	}
	choosePanel(e) {
		this.#p.panel = e, this.#g = e, this.#x = "", this.#i && this.#te();
	}
	get tab() {
		return this.#r;
	}
	localized() {
		this.#a.localized();
	}
	get records() {
		return this.#d;
	}
	#W(e, t) {
		e?.defaultPrevented || e?.button > 0 || e?.metaKey || e?.ctrlKey || e?.shiftKey || e?.altKey || (e?.preventDefault?.(), this.#n.choose(t));
	}
	show(e) {
		let t = this.#r;
		this.#r = Qt.includes(e) ? e : $t;
		let n = !this.#i;
		this.#i = !0, this.#H("all-desc").checked = this.#n.descriptions?.() !== !1, !n && t === this.#r || this.#r !== "settings" && this.#r !== "logs" || this.load(), this.#ne(), this.render();
	}
	hide() {
		this.#i = !1, this.#D = null, this.#C.hide(), this.#e.hide(), this.#w.hide(), this.#a.hide(), this.#re(!0), this.render();
	}
	reconnected() {
		this.#re(!1), this.#C.reconnected(), this.#a.reconnected(), this.#ne(), this.#i && this.load();
	}
	async load() {
		this.#i && this.#n.hass()?.callWS && (this.#r === "profiles" ? await this.#e.load() : this.#r === "backups" ? await this.#w.load() : (this.#r === "settings" && (this.#K(), await this.#G()), await this.#te()));
	}
	panels(e) {
		if (this.#e.panels(e), !this.#i) return;
		let t = JSON.stringify((Array.isArray(e) ? e : []).map((e) => [e?.entry_id, e?.title]));
		if (t !== this.#T) {
			let e = this.#T === null;
			this.#T = t, !e && this.#r === "backups" && this.#w.load();
		}
		(this.#r === "settings" || this.#r === "logs") && this.#te();
		let n = JSON.stringify((Array.isArray(e) ? e : []).map((e) => [e?.entry_id, e?.state]));
		if (this.#r === "settings" && n !== this.#V) {
			let e = this.#V === null;
			this.#V = n, e || this.#K();
		}
	}
	changed(e) {
		this.#i && (e === "logs" && (this.#r === "settings" || this.#r === "logs") ? this.#te() : e === "search" && this.#r === "settings" ? this.#G() : e === "gestures" && this.#r === "settings" ? this.#K() : e === "profiles" && this.#r === "profiles" ? this.#e.changed() : e === "backups" && this.#r === "backups" && this.#w.load());
	}
	async #G() {
		try {
			let e = await this.#n.hass().callWS({ type: "panel_assistant/known_panel_search" });
			this.#i && typeof e?.enabled == "boolean" && (this.#O = e, this.#k || (this.#H("search-on").checked = e.enabled));
		} catch {}
		this.render();
	}
	async #K() {
		try {
			let e = ++this.#M, t = await this.#n.hass().callWS({ type: "panel_assistant/gestures" });
			this.#i && this.#q(e, t);
		} catch {}
		this.render();
	}
	#q(e, t) {
		e < this.#N || !_n(t) || (this.#N = e, this.#j = t);
	}
	#J(e, t) {
		t === "none" && this.#P.delete(e), this.#F.set(e, t), this.#B = t === "none" ? "add" : e, this.#Y(`set:${e}`, {
			type: "panel_assistant/gestures/set",
			trigger: e,
			action: t
		});
	}
	#Y(e, t) {
		this.#I.delete(e), this.#I.set(e, t), this.render(), this.#X();
	}
	async #X() {
		let e = this.#n.hass();
		if (!(this.#L || !e?.callWS)) {
			for (this.#L = !0; this.#I.size;) {
				let [t, n] = this.#I.entries().next().value;
				this.#I.delete(t), this.#R = {
					kind: "busy",
					key: "saving"
				}, this.render();
				try {
					let t = ++this.#M;
					this.#q(t, await e.callWS(n)), this.#R = {
						kind: "ok",
						key: n.entry_id ? "gestureResetDone" : "gestureSaved"
					};
				} catch (e) {
					this.#R = {
						kind: "error",
						key: ln[e?.code] ?? "errorFailed"
					};
				}
				n.action !== void 0 && !this.#I.has(t) && (this.#F.delete(n.trigger), this.#j?.bindings?.[n.trigger] === n.action && this.#P.delete(n.trigger));
			}
			this.#L = !1, this.render();
		}
	}
	#Z(e, t = null) {
		this.#z = e;
		let n = this.#U;
		e !== null && (j(this.#H("gesture-help-title"), n[q("Trigger", e)] ?? e), j(this.#H("gesture-help-text"), n[q("Desc", e)] ?? "")), vn(this.#H("gesture-help"), t, e !== null), this.render();
	}
	#Q(e) {
		let t = this.#j;
		N(this.#H("gesture-card"), !t);
		let n = this.#H("gesture-result");
		if (j(n, this.#R ? e[this.#R.key] : ""), N(this.#H("row-gesture-result"), !this.#R), M(n, "data-kind", this.#R ? this.#R.kind : null), M(this.#H("gesture-help-close"), "aria-label", e.close), j(this.#H("gesture-help-close"), "×"), !t) return;
		let r = /* @__PURE__ */ new Map([["none", e.gestureNothing]]), i = /* @__PURE__ */ new Set(), a = [];
		for (let { group: n, options: o } of t.menu) {
			let t = (Array.isArray(o) ? o : []).filter((e) => typeof e?.action == "string").map((t) => {
				let a = typeof t.name == "string" ? s(e[q("Target", n)] ?? "{name}", { name: t.name }) : e[q("Action", t.action)] ?? t.action;
				return r.set(t.action, a), t.ha === !0 && i.add(t.action), [t.action, a];
			});
			t.length && a.push([e[q("Group", n)] ?? String(n), t]);
		}
		let o = (e) => this.#F.get(e) ?? t.bindings[e] ?? "none", c = (e) => (Array.isArray(t.differs[e]) ? t.differs[e] : []).filter((e) => typeof e?.entry_id == "string" && typeof e.panel == "string" && typeof e.action == "string"), l = t.triggers.filter((e) => o(e) !== "none" || c(e).length || this.#P.has(e)), u = t.triggers.filter((e) => !l.includes(e)), d = JSON.stringify([a, this.#n.hass()?.language]), f = /* @__PURE__ */ new Map(), p = [...l.map((e) => ({
			trigger: e,
			current: o(e),
			differs: c(e)
		})), {
			trigger: null,
			free: u
		}], m = F(this.#H("gesture-rows"), p, (e) => e.trigger ?? "add", (e) => JSON.stringify([
			e,
			d,
			e.trigger !== null && this.#z === e.trigger
		]), (t) => t.trigger === null ? this.#ee(t.free, e) : this.#$(t, e, a, r, i));
		for (let e of m) f.set(e.rowKey, e.gestureSelect);
		this.#B !== null && (f.get(this.#B)?.focus?.(), this.#B = null);
	}
	#$({ trigger: e, current: t, differs: n }, r, i, a, o) {
		let c = r[q("Trigger", e)] ?? e, l = c.split(" "), u = l.pop(), d = J("span");
		l.length && d.append(J("span", {}, `${l.join(" ")} `));
		let f = J("span", { class: "flabel-tail" }, u), p = J("button", {
			class: "info-btn",
			type: "button",
			id: `gesture-info-${e}`,
			"aria-controls": "gesture-help",
			"aria-expanded": String(this.#z === e),
			"aria-label": s(r.gestureAbout, { gesture: c })
		});
		p.addEventListener("click", () => this.#Z(this.#z === e ? null : e, p)), f.append(p), d.append(f);
		let m = J("div", { class: "flabel" });
		m.append(d, J("small", { class: "fsum" }, r[q("Desc", e)] ?? ""));
		let h = a.get(t) ?? t;
		h.length > un && m.append(J("small", { class: "gesture-full" }, h)), o.has(t) && m.append(J("small", { class: "fsum" }, r.gestureRunsInHa));
		for (let t of n) {
			let n = J("small", { class: "cfg-row-message" }), i = J("button", {
				class: "linkbtn",
				type: "button",
				id: `gesture-reset-${e}-${t.entry_id}`,
				"aria-label": s(r.gestureResetLabel, {
					gesture: c,
					panel: t.panel
				})
			}, r.gestureReset);
			i.addEventListener("click", () => this.#Y(`reset:${t.entry_id}:${e}`, {
				type: "panel_assistant/gestures/reset",
				entry_id: t.entry_id,
				trigger: e
			})), n.append(J("span", { class: "pill dot" }, r.gestureDiffers), J("span", {}, `${s(r.gestureDiffersLine, {
				panel: t.panel,
				action: a.get(t.action) ?? t.action
			})} `), i), m.append(n);
		}
		let g = J("select", {
			class: "pkgsel",
			id: `gesture-select-${e}`,
			"aria-label": c
		});
		g.append(hn("none", r.gestureNothing));
		for (let [e, t] of i) {
			let n = J("optgroup", { label: e });
			n.append(...t.map(([e, t]) => hn(e, t))), g.append(n);
		}
		g.value = t, g.addEventListener("change", (n) => {
			let r = n?.target?.value ?? g.value;
			r !== t && this.#J(e, r);
		});
		let _ = J("div", { class: "fctl" });
		_.append(g);
		let v = J("div", {
			class: "frow",
			id: `gesture-${e}`
		});
		return v.append(m, _), v.gestureSelect = g, v;
	}
	#ee(e, t) {
		let n = J("select", {
			id: "gesture-add-select",
			"aria-label": t.gestureAdd
		});
		n.append(hn("", t.gestureChoose), ...e.map((e) => hn(e, t[q("Trigger", e)] ?? e))), n.value = "", n.addEventListener("change", (t) => {
			let r = t?.target?.value ?? n.value;
			e.includes(r) && (this.#P.add(r), this.#B = r, this.render());
		});
		let r = J("div", { class: "flabel" });
		r.append(J("span", {}, t.gestureAdd), J("small", { class: "fsum" }, t.gestureAddDesc));
		let i = J("div", { class: "fctl" });
		i.append(n);
		let a = J("div", {
			class: "frow",
			id: "gesture-add"
		});
		return a.append(r, i), a.hidden = e.length === 0, a.gestureSelect = n, a;
	}
	async #te() {
		let e = this.#g;
		try {
			let t = await this.#n.hass().callWS({ type: "panel_assistant/fleet_log_policy" });
			if (!this.#i || !t?.policy || !Array.isArray(t.panels)) return;
			this.#o = t, e !== null && e === this.#g && (this.#g = null, this.#x = ""), !this.#s && !this.#c && this.#ie(t.policy);
		} catch {}
		this.render();
	}
	#ne() {
		let e = this.#n.hass();
		if (!(this.#i && this.#r === "logs" && e?.connection?.subscribeMessage)) {
			this.#re(!0);
			return;
		}
		if (this.#f?.connection === e.connection) return;
		this.#re(!0);
		let t = {
			connection: e.connection,
			unsubscribe: null
		};
		this.#f = t, t.unsubscribe = Promise.resolve().then(() => e.connection.subscribeMessage((e) => {
			if (this.#f !== t || !e || e.kind !== "backlog" && e.kind !== "records") return;
			let n = typeof e.epoch == "string" ? e.epoch : null;
			n !== this.#v && (this.#v = n, this.#y = 0, this.#b = null);
			let r = (Array.isArray(e.records) ? e.records : []).filter(xn).filter((e) => !n || !Number.isSafeInteger(e.sequence) || e.sequence < 1 || (this.#y = Math.max(this.#y, e.sequence), this.#b === null || e.sequence > this.#b));
			if (e.kind === "backlog") this.#d = Sn([], r, !0);
			else if (e.kind === "records") this.#d = Sn(this.#d, r);
			else return;
			this.render();
		}, { type: "panel_assistant/fleet_logs" }, { resubscribe: !1 })), t.unsubscribe.catch(() => {
			this.#f === t && (this.#f = null);
		});
	}
	#re(e) {
		let t = this.#f;
		this.#f = null, e && t?.unsubscribe?.then((e) => e()).catch(() => {});
	}
	#ie(e) {
		this.#ae(), this.#H("log-destination").value = e.destination, this.#H("log-host").value = e.host ?? "", this.#H("log-port").value = String(e.port ?? 514), this.#H("log-also").checked = e.also_home_assistant === !0, this.#H("log-app-level").value = String(e.app_level), this.#H("log-system-level").value = String(e.system_level);
	}
	#ae() {
		let e = this.#U, t = JSON.stringify([
			e,
			this.#o?.saved ?? [],
			this.#o?.panels?.map((e) => [e.entry_id, e.title]) ?? []
		]);
		if (t === this.#x) return;
		this.#x = t;
		let n = rn.map((t) => [String(t), e[on[t]]]);
		gn(this.#H("log-destination"), [
			["none", e.destinationOff],
			["home_assistant", e.destinationHomeAssistant],
			["udp", e.destinationUdp],
			["tcp", e.destinationTcp],
			["http", e.destinationHttp],
			...(this.#o?.saved ?? []).map((t) => [`saved:${t.did}`, s(e.destinationSaved, {
				endpoint: `${t.host}:${t.port}`,
				protocol: t.protocol,
				panel: t.panel
			})])
		]), gn(this.#H("log-app-level"), n), gn(this.#H("log-system-level"), [["0", e.levelOff], ...n]), gn(this.#H("log-source"), [
			["", e.sourceAll],
			["app", e.sourceApp],
			["system", e.sourceSystem],
			["console", e.sourceConsole]
		]), gn(this.#H("log-priority"), n), this.#H("log-priority").value = String(this.#p.priority);
		let r = this.#o?.panels ?? [];
		this.#o && this.#p.panel && this.#p.panel !== this.#g && !r.some((e) => e.entry_id === this.#p.panel) && (this.#p.panel = ""), gn(this.#H("log-panel"), [["", e.allPanels], ...r.map((e) => [e.entry_id, e.title])]), this.#H("log-panel").value = this.#p.panel;
	}
	async #oe() {
		let e = this.#n.hass();
		if (!e?.callWS) return;
		if (this.#c) {
			this.#l = !0;
			return;
		}
		let t = this.#H("log-destination").value;
		if (sn.has(t) && !this.#H("log-host").value.trim()) {
			this.#u = {
				kind: "error",
				key: "errorHost"
			}, this.render();
			return;
		}
		this.#c = !0;
		let n = this.#S;
		this.#u = {
			kind: "busy",
			key: "saving"
		}, this.render();
		let r = {
			type: "panel_assistant/fleet_log_policy/set",
			destination: t,
			app_level: Number(this.#H("log-app-level").value),
			system_level: Number(this.#H("log-system-level").value),
			also_home_assistant: this.#H("log-also").checked === !0
		};
		sn.has(t) && (r.host = this.#H("log-host").value, r.port = Number(this.#H("log-port").value) || 514);
		try {
			let t = await e.callWS(r);
			this.#o = t, this.#S === n && (this.#s = !1, this.#ie(t.policy)), this.#u = {
				kind: "ok",
				key: "saved"
			};
		} catch (e) {
			this.#u = {
				kind: "error",
				key: cn[e?.code] ?? "errorFailed"
			};
		} finally {
			this.#c = !1;
		}
		this.#l ? (this.#l = !1, this.#oe()) : this.render();
	}
	async #se() {
		let e = this.#n.hass();
		if (!(!e?.callWS || this.#k)) {
			this.#k = !0, this.#A = {
				kind: "busy",
				key: "saving"
			}, this.render();
			try {
				this.#O = await e.callWS({
					type: "panel_assistant/known_panel_search/set",
					enabled: this.#H("search-on").checked === !0
				}), this.#A = {
					kind: "ok",
					key: "searchSaved"
				};
			} catch {
				this.#A = {
					kind: "error",
					key: "errorFailed"
				};
			} finally {
				this.#k = !1;
			}
			this.#O && (this.#H("search-on").checked = this.#O.enabled === !0), this.render();
		}
	}
	#ce() {
		let e = this.#o?.panels;
		if (!e) return null;
		if (this.#o.policy?.destination === "none") return {
			key: "logsOff",
			settings: !0
		};
		let t = e.find((e) => e.entry_id === this.#p.panel);
		return t?.logs === "not_connected" ? {
			key: "logsNotConnected",
			panel: t.title
		} : t?.logs === "not_offered" ? {
			key: "logsNotOffered",
			panel: t.title
		} : t?.logs === "off" ? {
			key: "logsOff",
			settings: !0
		} : null;
	}
	render() {
		let e = this.#t, t = this.#U;
		N(e.querySelector("#all"), !this.#i);
		for (let [e, n] of Object.entries(mn)) j(this.#H(e), t[n]);
		M(this.#H("log-help-button"), "aria-label", t.logsHelp), M(this.#H("log-help-close"), "aria-label", t.close), M(this.#H("all-menu"), "aria-label", t.menu), j(this.#H("all-menu"), "☰"), j(this.#H("log-help-close"), "×");
		for (let e of Qt) {
			let t = this.#H(`tab-${e}`);
			M(t, "class", e === this.#r ? "active" : null), M(t, "aria-current", e === this.#r ? "page" : null);
		}
		let n = Qt.map((e) => t[mn[`tab-${e}`]]).join("\n");
		if (this.#i && n !== this.#D && this.#E.fit() && (this.#D = n), N(this.#H("all-settings"), this.#r !== "settings"), N(this.#H("all-logs"), this.#r !== "logs"), this.#i && this.#r === "entities" ? this.#C.show() : this.#C.hide(), this.#i && this.#r === "profiles" ? this.#e.show() : this.#e.hide(), this.#i && this.#r === "backups" ? this.#w.show() : this.#w.hide(), this.#i && this.#r === "overview" ? this.#a.show() : this.#a.hide(), !this.#i) return;
		this.#ae();
		let r = this.#H("log-destination").value;
		N(this.#H("row-host"), !sn.has(r)), N(this.#H("row-port"), !sn.has(r)), N(this.#H("row-also"), !sn.has(r) && !r.startsWith("saved:"));
		let i = this.#H("log-result");
		j(i, this.#u ? t[this.#u.key] : ""), N(this.#H("row-result"), !this.#u), M(i, "data-kind", this.#u ? this.#u.kind : null), N(this.#H("search-card"), !this.#O), M(this.#H("all-settings-cards"), "class", this.#H("all-desc").checked === !1 ? "cards cfg-nosum" : "cards"), this.#Q(t);
		let a = this.#H("search-result");
		j(a, this.#A ? t[this.#A.key] : ""), N(this.#H("row-search-result"), !this.#A), M(a, "data-kind", this.#A ? this.#A.kind : null);
		let o = this.#ce();
		N(this.#H("logs-note"), !o), j(this.#H("logs-note-text"), o ? s(t[o.key], { panel: o.panel ?? "" }) : ""), N(this.#H("logs-note-link"), !o?.settings);
		let c = this.#H("log-pause");
		j(c, this.#_ ? t.resume : t.pause), M(c, "class", this.#_ ? "pbtn on" : "pbtn"), M(c, "aria-pressed", String(!!this.#_)), M(this.#H("log-filter"), "placeholder", t.filterText), M(this.#H("log-filter"), "aria-label", t.filterText);
		let l = Tn(this.#_ ?? this.#d, this.#p).slice(0, tn), u = this.#H("log-list"), d = this.#m ? null : Dn(u);
		F(u, l, (e) => e, () => "", (e) => {
			let t = document.createElement("div");
			t.setAttribute("class", `lg-line lg-${an[e.priority]}`);
			let n = [
				["lg-meta", bn(e.timestamp)],
				["lg-panel", e.panel],
				["lg-meta", `${e.source} ${an[e.priority]}/${e.tag}(${e.pid})`],
				["lg-msg", e.message]
			];
			for (let [e, r] of n) {
				let n = document.createElement("span");
				n.setAttribute("class", e), n.textContent = r, t.append(n);
			}
			return t;
		}), N(u, l.length === 0), N(this.#H("logs-empty"), l.length !== 0), this.#m ? this.#le(0) : d && Array.from(u.children).includes(d.row) && this.#le(d.row.offsetTop - d.offset);
	}
	#le(e) {
		let t = this.#H("log-list");
		t.scrollTop !== e && (this.#h = e, t.scrollTop = e, this.#h !== null && (this.#h = t.scrollTop));
	}
};
function Dn(e) {
	let t = e.scrollTop;
	for (let n of e.children) if (n.offsetTop + n.offsetHeight > t) return {
		row: n,
		offset: n.offsetTop - t
	};
	return null;
}
// src/sidebar-panel.mjs
var On = "https://github.com/panel-assistant/ha-integration", kn = "M12 .297c-6.63 0-12 5.373-12 12 0 5.303 3.438 9.8 8.205 11.385.6.113.82-.258.82-.577 0-.285-.01-1.04-.015-2.04-3.338.724-4.042-1.61-4.042-1.61C4.422 18.07 3.633 17.7 3.633 17.7c-1.087-.744.084-.729.084-.729 1.205.084 1.838 1.236 1.838 1.236 1.07 1.835 2.809 1.305 3.495.998.108-.776.417-1.305.76-1.605-2.665-.3-5.466-1.332-5.466-5.93 0-1.31.465-2.38 1.235-3.22-.135-.303-.54-1.523.105-3.176 0 0 1.005-.322 3.3 1.23.96-.267 1.98-.399 3-.405 1.02.006 2.04.138 3 .405 2.28-1.552 3.285-1.23 3.285-1.23.645 1.653.24 2.873.12 3.176.765.84 1.23 1.91 1.23 3.22 0 4.61-2.805 5.625-5.475 5.92.42.36.81 1.096.81 2.22 0 1.606-.015 2.896-.015 3.286 0 .315.21.69.825.57C20.565 22.092 24 17.592 24 12.297c0-6.627-5.373-12-12-12", An = "panel-assistant-ui", jn = "panel-assistant-config-view", Mn = "ha-paneld.configure.view.v1";
function Nn(e) {
	return !e || typeof e.advanced != "boolean" || typeof e.descriptions != "boolean" || !Array.isArray(e.revealed) || e.revealed.length > 100 || !e.revealed.every((e) => typeof e == "string" && e.length <= 128) || e.filter !== void 0 && (typeof e.filter != "string" || e.filter.length > 512) ? null : {
		advanced: e.advanced,
		descriptions: e.descriptions,
		revealed: e.revealed,
		filter: e.filter ?? ""
	};
}
var Pn = "panel-assistant-wait", Fn = "panel-assistant-ready", In = "panel-assistant-move", Ln = "panel-assistant-moves", Rn = /^[A-Za-z0-9_-]{1,64}$/, zn = 2e3, Bn = 15e4, Vn = "allow-scripts allow-forms allow-downloads allow-modals allow-popups allow-popups-to-escape-sandbox", Hn = "/config/integrations/dashboard/add?domain=panel_assistant", Un = "/config/integrations/integration/panel_assistant", Wn = /* @__PURE__ */ new Set([
	"reachable",
	"unreachable",
	"not_loaded",
	"restarting"
]), Gn = /* @__PURE__ */ new Set([
	"update",
	"settings",
	"recovery",
	"reboot"
]), Kn = "panel_assistant/sidebar_updates", qn = 5e3, Jn = /* @__PURE__ */ new Set([
	"current",
	"added",
	"updated",
	"removed"
]), Yn = /* @__PURE__ */ new Map([
	["timeout", "connectionTimeout"],
	["refused", "connectionRefused"],
	["tls", "connectionTls"],
	["dns", "connectionDns"],
	["invalid", "connectionInvalid"],
	["identity", "connectionIdentity"],
	["failed", "connectionFailed"],
	["answered", "connectionAnswered"]
]);
function Xn(e) {
	return typeof e?.address == "string" && e.address.length > 0 && e.address.length <= 512 && Yn.has(e.outcome) ? {
		address: e.address,
		outcome: e.outcome
	} : null;
}
function Zn(e) {
	if (typeof e?.live_session == "boolean") return {
		live_session: e.live_session,
		last_success: typeof e.last_success == "string" && Number.isFinite(Date.parse(e.last_success)) ? e.last_success : null,
		attempt: Xn(e.attempt),
		recovery: Array.isArray(e.recovery) ? e.recovery.slice(0, 8).map(Xn).filter(Boolean) : []
	};
}
function Qn(e, t, n) {
	let r = Math.max(0, Math.floor((Date.now() - e) / 1e3)), [i, o] = [
		[86400, "connectionDays"],
		[3600, "connectionHours"],
		[60, "connectionMinutes"],
		[1, "connectionSeconds"]
	].find(([e]) => r >= e) ?? [1, "connectionSeconds"], c = new Intl.NumberFormat(a(n)).format(Math.floor(r / i));
	return s(t[o], { count: c });
}
function $n(e) {
	if (!e || !Array.isArray(e.panels) || e.panels.length > 200) throw Error("invalid panels");
	let t = /* @__PURE__ */ new Set();
	return e.panels.map((e) => {
		if (!e || typeof e.entry_id != "string" || !/^[A-Za-z0-9_-]{1,64}$/.test(e.entry_id) || t.has(e.entry_id) || typeof e.title != "string" || e.title.length > 256 || !Wn.has(e.state) || e.state === "restarting" && !Gn.has(e.reason) || e.device_id !== null && e.device_id !== void 0 && typeof e.device_id != "string" || e.catalog !== void 0 && !(Number.isSafeInteger(e.catalog) && e.catalog >= 0)) throw Error("invalid panel");
		t.add(e.entry_id);
		let n = Zn(e.connection);
		return {
			entry_id: e.entry_id,
			title: e.title,
			state: e.state,
			device_id: e.device_id ?? null,
			catalog: e.catalog ?? 0,
			...n ? { connection: n } : {},
			...e.state === "restarting" ? { reason: e.reason } : {}
		};
	});
}
function er(e) {
	return typeof e == "string" ? e.match(/^\/api\/panel_assistant\/embed\/([A-Za-z0-9_-]{43})\/$/)?.[1] ?? null : null;
}
var tr = /* @__PURE__ */ new Set([
	"configure",
	"setup",
	"install",
	"entities"
]);
function nr(e) {
	let [t = "", n, r] = typeof e == "string" ? e.slice(1).split("/") : [];
	return t === "all" ? {
		entryId: t,
		suffix: Qt.includes(n) ? n : ""
	} : t && n === "profiles" ? {
		entryId: "all",
		suffix: n,
		replace: !0
	} : t && n === "logs" ? {
		entryId: "all",
		suffix: n,
		replace: !0,
		panel: t
	} : tr.has(n) ? {
		entryId: t,
		suffix: /^[A-Za-z0-9_-]{1,64}$/.test(r ?? "") ? `${n}#${r}` : n
	} : {
		entryId: t,
		suffix: ""
	};
}
function rr(e, t = "en") {
	return s(o("sidebar", t).opening, { panel: typeof e == "string" ? e : "" });
}
var ir = 0, ar = () => `panel-assistant-${++ir}`, or = (e, t, n) => `${It(e)}${t ? "/" + t : ""}${t && n ? "/" + n : ""}`;
function Y(e) {
	history.pushState(null, "", e), window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: !1 } }));
}
var sr = class extends HTMLElement {
	get #e() {
		return o("sidebar", this.#t?.language);
	}
	#t;
	#n;
	#r;
	#i = !1;
	#a;
	#o = null;
	#s = "loading";
	#c = 0;
	#l = "";
	#u = null;
	#d = null;
	#f = null;
	#p = null;
	#m = null;
	#h = null;
	#g = null;
	#_ = null;
	#v = null;
	#y = () => this.#ue();
	#b;
	#x = $t;
	#S;
	#C;
	#w = () => this.#X();
	#T = (e) => {
		let t = this.shadowRoot.querySelector("#frame");
		if (e.currentTarget !== t || !t.getAttribute("src")) return;
		let n = ++this.#A;
		this.#$(() => this.#j >= n, zn);
	};
	#E = /* @__PURE__ */ new Map();
	#D = 0;
	#O = !1;
	#k = null;
	#A = 0;
	#j = 0;
	#M() {
		try {
			return Nn(JSON.parse(localStorage.getItem(Mn))) ?? this.#k;
		} catch {
			return this.#k;
		}
	}
	#N = (e) => {
		let t = this.shadowRoot.querySelector("#frame"), n = e.data?.type;
		if (e.data?.type === jn && e.source && e.source === t.contentWindow && this.#p?.state === "open") {
			if (e.data.read === !0) {
				try {
					this.#k = Nn(JSON.parse(localStorage.getItem(Mn))) ?? this.#k;
				} catch {}
				this.#re({
					type: jn,
					value: this.#k
				});
			} else {
				let t = Nn(e.data.value);
				if (!t) return;
				this.#k = t;
				try {
					localStorage.setItem(Mn, JSON.stringify(t));
				} catch {}
			}
		} else if (n === In && e.source && e.source === t.contentWindow) {
			let t = this.#p, n = e.data.page, r = tr.has(n) && Rn.test(e.data.anchor ?? "") ? e.data.anchor : "";
			if (t?.state !== "open" || !(n === "" || tr.has(n)) || n === t.page && r === (t.anchor ?? "")) return;
			t.page = this.#b = n, t.anchor = r, Y(or(t.entryId, n, r));
		} else (n === Pn || n === Fn) && e.source && e.source === t.contentWindow ? (t.getAttribute("src") && (t.dataset.ready = String(n === Fn), this.#j++, n === Pn ? this.#ee() : (this.#Q(e.data.page), this.#re({ type: Ln }))), this.#fe()) : this.#ae(e);
	};
	constructor() {
		super(), this.attachShadow({ mode: "open" }), this.shadowRoot.innerHTML = `<style>${f(c + l + fn)}
      :host{display:block;height:100vh;height:100dvh;overflow:hidden;color:var(--primary-text-color,#212121)}
      [hidden]{display:none!important}
      .root{display:flex;flex-direction:column;height:100%;overflow:hidden}
      header{display:flex;flex-wrap:wrap;flex-shrink:0;align-items:center;gap:8px;min-height:56px;padding:4px 12px 4px 20px;font-size:1rem;background:var(--app-header-background-color,var(--primary-color,#03a9f4));color:var(--app-header-text-color,#fff);border-bottom:1px solid var(--divider-color,#e0e0e0);box-sizing:border-box}
      h1{font-size:1.25rem;font-weight:400;margin:0}
      #icon{width:48px;height:36px;flex-shrink:0}
      #version{margin:0 8px 0 0;font-size:.875rem;opacity:.8}
      /* The header's own controls. All panels' links and its tab bar's menu button are the app's components and take nothing from these. */
      button:where(:not(.navburger)),select,header a{font:inherit;font-size:1rem;min-height:44px;box-sizing:border-box;border-radius:6px}
      button:where(:not(.navburger)){display:inline-flex;align-items:center;justify-content:center;min-width:44px;padding:0;color:inherit;background:transparent;border:0;cursor:pointer}
      button svg{width:24px;height:24px;fill:currentColor}
      #menu,#overflow{position:relative;flex-shrink:0;width:48px;height:48px;border-radius:50%}
      /* The alert dot is Home Assistant's own menu-button dot. */
      #dot{pointer-events:none;position:absolute;top:9px;inset-inline-end:7px;width:12px;height:12px;box-sizing:content-box;background:var(--accent-color,#ff9800);border-radius:50%;border:2px solid var(--app-header-background-color,var(--primary-color,#03a9f4))}
      label{display:flex;align-items:center;gap:8px;flex:0 0 auto;max-width:100%;min-width:0}
      select{flex:1 1 auto;width:auto;min-width:0;max-width:100%;text-overflow:ellipsis;padding:0 8px;color:#212121;background:#fff;border:1px solid rgba(0,0,0,.15)}
      #spacer{flex:1 1 auto}
      header a{display:inline-flex;align-items:center;gap:6px;min-height:44px;padding:0 12px;color:inherit;text-decoration:none}
      header a svg{width:20px;height:20px;fill:currentColor}
      #github,#add,#settings,#device{min-height:36px}
      #github{min-width:36px;padding:0;justify-content:center}
      #github svg{width:20px;height:20px}
      #add{background:#fff;color:#0288d1;padding:0 14px}
      #add svg{width:18px;height:18px}
      #settings{min-width:36px;padding:0;justify-content:center}
      #settings svg{width:22px;height:22px}
      #device{min-width:36px;padding:0;justify-content:center}
      #device svg{width:20px;height:20px}
      #slot,#more{display:contents}
      .menu-icon,.item-label,#backdrop{display:none}
      #add-label{display:inline}
      /* Loading and failure fill the pane as one shared card: a pill word, one line, a quiet next step. */
      .state{box-sizing:border-box;flex:1;min-height:0;overflow:auto;display:flex;align-items:center;justify-content:safe center;padding:20px}
      .state .card{width:100%;max-width:520px;margin:0;display:flex;flex-direction:column;align-items:flex-start;gap:12px;color:var(--text)}
      .state .card p{margin:0;line-height:1.5}
      .state .title{font-size:1.5rem;font-weight:300;line-height:1.25;overflow-wrap:anywhere}
      .state .dim{color:var(--dim)}
      #connection-details{max-width:100%;overflow-wrap:anywhere}
      #report-dialog{box-sizing:border-box;width:min(520px,calc(100% - 32px));max-height:calc(100% - 32px);overflow:auto;border:1px solid var(--divider-color);border-radius:12px;padding:20px;background:var(--card-background-color);color:var(--primary-text-color)}
      #report-dialog::backdrop{background:#0008}
      #report-dialog h2{margin:0}
      #report-dialog textarea,#report-dialog input{box-sizing:border-box;width:100%;margin:8px 0;font:inherit;color:inherit;background:var(--primary-background-color)}
      #report-dialog textarea{resize:vertical}
      #report-dialog label{display:block}
      .report-actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}
      .report-button{font:inherit;padding:8px 12px;border:1px solid var(--divider-color);border-radius:6px;color:inherit;background:var(--primary-background-color)}
      .report-button:not(:disabled){cursor:pointer}
      .report-button:disabled{opacity:.6}
      #connection-details h2{font-size:1rem;margin:0 0 6px}
      #connection-details ul{margin:0;padding-inline-start:1.35em;line-height:1.5}
      #pickles{width:180px;max-width:100%;height:180px;object-fit:contain;flex-shrink:0;align-self:center}
      #status{margin:0;padding:16px;color:var(--secondary-text-color,#727272)}
      #empty-backups{align-self:flex-start;margin:0 16px;color:var(--link-text-color,var(--primary-color,#0288d1))}
      iframe{flex:1;min-height:0;border:0;width:100%;display:block;background:var(--bg);color-scheme:light}
      :host([theme="dark"]) iframe{color-scheme:dark}
      /* On a phone the header is one row like Home Assistant's own panels: menu button, picker, and a
         vertical ellipsis that opens the remaining links as a menu. The picker caption stays for screen readers. */
      [data-narrow] header{position:relative;flex-wrap:nowrap;gap:4px;padding:3px 4px}
      [data-narrow] #icon,[data-narrow] #spacer{display:none}
      [data-narrow] #picker{flex:1 1 auto;min-width:0}
      [data-narrow] #picker>span{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap}
      [data-narrow] select{flex:1 1 auto;width:100%;min-width:0;text-overflow:ellipsis}
      [data-narrow] #more{display:none}
      [data-narrow] #more[data-open]{display:flex;flex-direction:column;position:absolute;z-index:2;top:calc(100% - 4px);inset-inline-end:4px;min-width:200px;max-width:calc(100% - 8px);padding:8px 0;box-sizing:border-box;background:var(--card-background-color,#fff);color:var(--primary-text-color,#212121);border-radius:4px;box-shadow:0 2px 4px -1px rgba(0,0,0,.2),0 4px 5px rgba(0,0,0,.14),0 1px 10px rgba(0,0,0,.12)}
      [data-narrow] #more a{justify-content:flex-start;gap:16px;width:100%;min-height:48px;padding:0 16px;border-radius:0;background:none;color:inherit}
      [data-narrow] #more a:focus-visible,[data-narrow] #more a:hover{background:var(--secondary-background-color,rgba(0,0,0,.06))}
      [data-narrow] #more a svg{width:24px;height:24px;flex-shrink:0;fill:var(--secondary-text-color,#727272)}
      [data-narrow] #more .menu-icon{display:block}
      [data-narrow] #more .wide-icon{display:none}
      [data-narrow] #more .item-label{display:inline}
      [data-narrow] #device{order:1}
      [data-narrow] #add{order:2}
      [data-narrow] #settings{order:3}
      [data-narrow] #github{order:4}
      [data-narrow] #backdrop:not([hidden]){display:block;position:fixed;inset:0;z-index:1}${D}
    </style><div class="root" id="root"><header>
      <button id="menu" type="button"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3,6H21V8H3V6M3,11H21V13H3V11M3,16H21V18H3V16Z"/></svg><span id="dot"></span></button>
      <img id="icon" src="${m}" alt="">
      <h1 id="title" data-message="title"></h1><span id="version"></span>${O}
      <label id="picker"><span data-message="choosePanel"></span><select id="panels"></select></label>
      <button id="overflow" type="button" aria-haspopup="menu" aria-expanded="false" aria-controls="more"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12,16A2,2 0 0,1 14,18A2,2 0 0,1 12,20A2,2 0 0,1 10,18A2,2 0 0,1 12,16M12,10A2,2 0 0,1 14,12A2,2 0 0,1 12,14A2,2 0 0,1 10,12A2,2 0 0,1 12,10M12,4A2,2 0 0,1 14,6A2,2 0 0,1 12,8A2,2 0 0,1 10,6A2,2 0 0,1 12,4Z"/></svg></button>
      <div id="backdrop"></div>
      <div id="more">
      <a id="device"><svg class="wide-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M8.59,16.58L13.17,12L8.59,7.41L10,6L16,12L10,18L8.59,16.58Z"/></svg><svg class="menu-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M19,18H5V6H19M21,4H3C1.89,4 1,4.89 1,6V18A2,2 0 0,0 3,20H21A2,2 0 0,0 23,18V6C23,4.89 22.1,4 21,4Z"/></svg><span class="item-label" data-message="showDevice"></span></a>
      <div id="spacer"></div>
      <a id="github" href="${On}" target="_blank" rel="noopener"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="${kn}"/></svg><span class="item-label" data-message="github"></span></a>
      <a id="add"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M19,13H13V19H11V13H5V11H11V5H13V11H19V13Z"/></svg><span id="add-label" class="item-label" data-message="addPanel"></span></a>
      <a id="settings"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12,15.5A3.5,3.5 0 0,1 8.5,12A3.5,3.5 0 0,1 12,8.5A3.5,3.5 0 0,1 15.5,12A3.5,3.5 0 0,1 12,15.5M19.43,12.97C19.47,12.65 19.5,12.33 19.5,12C19.5,11.67 19.47,11.34 19.43,11L21.54,9.37C21.73,9.22 21.78,8.95 21.66,8.73L19.66,5.27C19.54,5.05 19.27,4.96 19.05,5.05L16.56,6.05C16.04,5.66 15.5,5.32 14.87,5.07L14.5,2.42C14.46,2.18 14.25,2 14,2H10C9.75,2 9.54,2.18 9.5,2.42L9.13,5.07C8.5,5.32 7.96,5.66 7.44,6.05L4.95,5.05C4.73,4.96 4.46,5.05 4.34,5.27L2.34,8.73C2.22,8.95 2.27,9.22 2.46,9.37L4.57,11C4.53,11.34 4.5,11.67 4.5,12C4.5,12.33 4.53,12.65 4.57,12.97L2.46,14.63C2.27,14.78 2.22,15.05 2.34,15.27L4.34,18.73C4.46,18.95 4.73,19.03 4.95,18.95L7.44,17.94C7.96,18.34 8.5,18.68 9.13,18.93L9.5,21.58C9.54,21.82 9.75,22 10,22H14C14.25,22 14.46,21.82 14.5,21.58L14.87,18.93C15.5,18.68 16.04,18.34 16.56,17.94L19.05,18.95C19.27,19.03 19.54,18.95 19.66,18.73L21.66,15.27C21.78,15.05 21.73,14.78 21.54,14.63L19.43,12.97Z"/></svg><span class="item-label" data-message="integrationSettings"></span></a>
      </div>
      <div id="slot"></div>
    </header><div id="failure" class="state" hidden><section class="card"><span id="failure-pill" class="pill dot"></span><img id="pickles" src="/panel_assistant/usb/pickles.svg" alt=""><p id="failure-status" class="title" role="status" aria-live="polite"></p><p id="pickles-story" data-message="picklesStory"></p><section id="connection-details" hidden><h2 data-message="connectionDetails"></h2><ul><li id="connection-poll"></li><li id="connection-session"></li><li id="connection-attempt"></li></ul></section><p id="next-step" class="dim"></p><button id="open-report" type="button" class="report-button" data-message="reportOpen" aria-haspopup="dialog" hidden></button></section></div><p id="status" role="status" aria-live="polite"></p><a id="empty-backups" href="${dn("backups")}" hidden></a><div id="loading" class="state" hidden><section class="card"><span id="loading-pill" class="pill dot" data-message="pillOpening"></span><p id="loading-text" class="title" role="status" aria-live="polite"></p><p id="loading-hint" class="wiz-status dim" data-message="loadingHint"></p></section></div>${pn}<iframe id="frame" sandbox="${Vn}"></iframe></div>
      <dialog id="report-dialog" aria-labelledby="report-title" aria-describedby="report-disclosure">
        <h2 id="report-title" data-message="reportOpen"></h2>
        <p id="report-disclosure" data-message="reportDisclosure"></p>
        <div id="report-preview" hidden>
          <label for="report-text" data-message="reportPreview"></label>
          <textarea id="report-text" readonly rows="6"></textarea>
          <button id="copy-report" type="button" class="report-button" data-message="reportCopy"></button>
        </div>
        <p id="report-status" role="status"></p>
        <div id="report-result" hidden>
          <label for="report-reference" data-message="reportReference"></label>
          <input id="report-reference" type="text" readonly>
          <button id="copy-reference" type="button" class="report-button" data-message="reportCopyReference"></button>
        </div>
        <p id="report-copy-status" role="status"></p>
        <div class="report-actions">
          <button id="close-report" type="button" class="report-button" data-message="reportClose" autofocus></button>
          <button id="send-report" type="button" class="report-button" data-message="reportSend" disabled></button>
        </div>
      </dialog>`;
		let e = this.shadowRoot;
		this.#C = new ce(e, {
			host: this,
			hass: () => this.#t,
			running: () => this.#n?.config?.version,
			navigate: Y
		}), this.#S = new En(e, {
			hass: () => this.#t,
			choose: (e) => this.#K(e),
			openPanel: (e) => Y(It(e)),
			descriptions: () => this.#M()?.descriptions ?? !0,
			setDescriptions: (e) => {
				let t = {
					...this.#M() ?? {
						advanced: !1,
						revealed: [],
						filter: ""
					},
					descriptions: e
				};
				this.#k = t;
				try {
					localStorage.setItem(Mn, JSON.stringify(t));
				} catch {}
			}
		});
		for (let t of e.querySelectorAll("[data-message]")) t.textContent = this.#e[t.dataset.message];
		e.querySelector("#open-report").addEventListener("click", () => this.#se()), e.querySelector("#close-report").addEventListener("click", () => this.#ue()), e.querySelector("#send-report").addEventListener("click", () => this.#ce()), e.querySelector("#copy-report").addEventListener("click", () => this.#le("#report-text")), e.querySelector("#copy-reference").addEventListener("click", () => this.#le("#report-reference")), e.querySelector("#report-dialog").addEventListener("cancel", (e) => {
			e.preventDefault(), this.#v?.status !== "reportSending" && this.#ue();
		});
		let t = e.querySelector("#menu");
		t.setAttribute("aria-label", this.#e.menu), t.hidden = !0, t.addEventListener("click", () => this.dispatchEvent(new CustomEvent("hass-toggle-menu", {
			bubbles: !0,
			composed: !0
		})));
		let n = e.querySelector("#overflow");
		n.setAttribute("aria-label", this.#e.more), n.setAttribute("title", this.#e.more), n.hidden = !0, e.querySelector("#backdrop").hidden = !0, e.querySelector("#dot").hidden = !0, n.addEventListener("click", () => this.#F(!this.#P())), e.querySelector("#backdrop").addEventListener("click", () => this.#F(!1)), e.querySelector("#root").addEventListener("keydown", (e) => {
			e.key === "Escape" && this.#P() && (this.#F(!1), n.focus?.());
		}), e.querySelector("#frame").setAttribute("title", this.#e.frameTitle), e.querySelector("#frame").setAttribute("name", ar()), e.querySelector("#frame").addEventListener("load", this.#T);
		let r = e.querySelector("#settings");
		r.setAttribute("aria-label", this.#e.integrationSettings), r.setAttribute("title", this.#e.integrationSettings);
		let i = e.querySelector("#github");
		i.setAttribute("aria-label", this.#e.github), i.setAttribute("title", this.#e.github), i.addEventListener("click", () => this.#F(!1));
		let a = e.querySelector("#device");
		a.setAttribute("aria-label", this.#e.device), a.setAttribute("title", this.#e.device), a.addEventListener("click", (e) => {
			let t = a.getAttribute("href");
			this.#F(!1), !(!t || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) && (e.preventDefault(), this.#p?.frameHistory && history.pushState(history.state, "", or(this.#u, this.#b)), Y(t));
		});
		for (let [t, n] of [["add", Hn], ["settings", Un]]) {
			let r = e.querySelector(`#${t}`);
			r.setAttribute("href", n), r.addEventListener("click", (e) => {
				this.#F(!1), !(e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) && (e.preventDefault(), Y(n));
			});
		}
		e.querySelector("#empty-backups").addEventListener("click", (e) => {
			e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || (e.preventDefault(), this.#K("backups"));
		}), e.querySelector("#panels").addEventListener("change", (e) => {
			let t = e.target.value;
			if (t === "all") {
				this.#K(this.#x);
				return;
			}
			let n = this.#b;
			this.#d = n ? {
				entryId: t,
				suffix: n
			} : null;
			let r = this.#u;
			this.#G(t), this.#u !== r && Y(or(t, n));
		}), this.#fe();
	}
	get hass() {
		return this.#t;
	}
	set hass(e) {
		let t = this.#t;
		this.#t = e;
		let n = e?.themes?.darkMode;
		typeof n == "boolean" && this.setAttribute?.("theme", n ? "dark" : "light"), this.isConnected && (this.#C.refresh(), this.#I(), (t?.localize !== e?.localize || !!t?.themes?.darkMode != !!n) && this.#S.localized(), t?.connection !== e?.connection || t?.user?.id !== e?.user?.id || t?.user?.is_admin !== e?.user?.is_admin ? this.#B() : (t?.language !== e?.language || !!t?.themes?.darkMode != !!e?.themes?.darkMode) && (this.#Z(), this.#q()));
	}
	get panel() {
		return this.#n;
	}
	set panel(e) {
		this.#n = e, this.shadowRoot.querySelector("#version").textContent = h(e?.config, this.#t?.language), this.#C.refresh();
	}
	get route() {
		return this.#r;
	}
	set route(e) {
		let t = this.#r?.path;
		if (this.#r = e, t === e?.path) return;
		this.#ue();
		let n = nr(e?.path);
		if (n.entryId === "all" || !n.entryId) {
			this.#d = null, n.panel && this.#S.choosePanel(n.panel);
			let e = n.suffix || this.#x, t = n.replace || !n.suffix ? "replace" : null;
			this.#u !== "all" || e !== this.#x ? this.#K(e, t) : t && history.replaceState(history.state, "", dn(e));
			return;
		}
		let r = this.#p;
		if (n.entryId === this.#u && r?.state === "open") {
			let [e, t = ""] = n.suffix.split("#");
			if (e === r.page && t === (r.anchor ?? "")) return;
			this.#ie(!0), this.#ne(), this.#te(r, n.suffix), this.#b = e, r.anchor = t, this.#fe();
		} else n.entryId === this.#u && r?.state === "opening" ? this.#d = n.suffix ? n : null : (this.#d = n.suffix ? n : null, this.#G(n.entryId));
	}
	get narrow() {
		return this.#i;
	}
	set narrow(e) {
		this.#i = e === !0;
		let t = this.shadowRoot, n = t.querySelector("#root");
		this.#i ? n.setAttribute("data-narrow", "") : n.removeAttribute("data-narrow"), t.querySelector("#menu").hidden = !this.#i, t.querySelector("#overflow").hidden = !this.#i, t.querySelector("#title").hidden = this.#i, t.querySelector("#version").hidden = this.#i;
		let r = t.querySelector("#more");
		this.#i ? r.setAttribute("role", "menu") : r.removeAttribute("role");
		for (let e of [
			"device",
			"github",
			"add",
			"settings"
		]) {
			let n = t.querySelector(`#${e}`);
			this.#i ? n.setAttribute("role", "menuitem") : n.removeAttribute("role");
		}
		this.#i || this.#F(!1), this.#I();
	}
	#P() {
		return this.shadowRoot.querySelector("#more").getAttribute("data-open") !== null;
	}
	#F(e) {
		let t = this.shadowRoot, n = t.querySelector("#more"), r = e && this.#i;
		r ? n.setAttribute("data-open", "") : n.removeAttribute("data-open"), t.querySelector("#backdrop").hidden = !r, t.querySelector("#overflow").setAttribute("aria-expanded", String(r));
	}
	#I() {
		let e = this.isConnected && this.#i ? this.#t?.connection : void 0, t = this.#h;
		if (t?.connection === e || (t && (this.#h = null, t.unsubscribe?.then((e) => e()).catch(() => {}), this.shadowRoot.querySelector("#dot").hidden = !0), !e?.subscribeMessage)) return;
		let n = {
			connection: e,
			notifications: {},
			unsubscribe: null
		};
		this.#h = n, n.unsubscribe = Promise.resolve().then(() => e.subscribeMessage((e) => this.#L(n, e), { type: "persistent_notification/subscribe" })), n.unsubscribe.catch(() => {});
	}
	#L(e, t) {
		if (this.#h === e && Jn.has(t?.type) && t.notifications && typeof t.notifications == "object") {
			if (t.type === "current") e.notifications = { ...t.notifications };
			else if (t.type === "removed") for (let n of Object.keys(t.notifications)) delete e.notifications[n];
			else e.notifications = {
				...e.notifications,
				...t.notifications
			};
			this.shadowRoot.querySelector("#dot").hidden = Object.keys(e.notifications).length === 0;
		}
	}
	connectedCallback() {
		window.addEventListener("message", this.#N), this.#B(), this.#I();
	}
	disconnectedCallback() {
		window.removeEventListener("message", this.#N), this.#ue(), this.#C.close(), clearTimeout(this.#_), clearTimeout(this.#m), this.#m = null, this.#c++, this.#H(!0), this.#z(), this.#Z(), this.#S.hide(), this.#I();
	}
	#R() {
		return this.#t?.user?.is_admin === !0;
	}
	#z() {
		this.#a?.removeEventListener?.("ready", this.#w), this.#a?.removeEventListener?.("disconnected", this.#y), this.#a = void 0;
	}
	#B() {
		this.#ue(), this.#z(), this.#Z(), this.#H(!0), this.#o = null, this.#l = "", this.#s = "loading", this.#R() && this.#t.connection && (this.#a = this.#t.connection, this.#a.addEventListener("ready", this.#w), this.#a.addEventListener("disconnected", this.#y)), this.#fe(), this.#V();
	}
	#V() {
		clearTimeout(this.#m), this.#m = null, this.#H(!0);
		let e = ++this.#c;
		if (this.#C.setIntegrationStatus(null), !this.#R()) {
			this.#fe();
			return;
		}
		let t = this.#t.connection, n = {
			connection: t,
			unsubscribe: null
		};
		this.#g = n, n.unsubscribe = Promise.resolve().then(() => t.subscribeMessage((e) => this.#U(n, e), { type: Kn }, { resubscribe: !1 })), n.unsubscribe.catch(() => {
			this.#g === n && e === this.#c && (this.#g = null, this.#o || (this.#s = "failed", this.#Z(), this.#fe()), this.#W());
		});
	}
	#H(e) {
		let t = this.#g;
		this.#g = null, e && t?.unsubscribe?.then((e) => e()).catch(() => {});
	}
	#U(e, t) {
		if (this.#g !== e || !t) return;
		if (t.kind === "changed") {
			this.#u === "all" && this.#S.changed(t.topic);
			return;
		}
		if (t.kind === "integration") {
			this.#C.setIntegrationStatus(t);
			return;
		}
		if (t.kind !== "panels") return;
		let n;
		try {
			n = $n(t);
		} catch {
			this.#o = null, this.#s = "failed", this.#Z(), this.#fe();
			return;
		}
		if (this.#o = n, this.#s = n.length ? "ready" : "empty", this.#u !== "all" && !n.some((e) => e.entry_id === this.#u)) {
			let e = nr(this.#r?.path).entryId;
			this.#u = n.some((t) => t.entry_id === e) ? e : "all";
		}
		this.#S.panels(n), this.#q();
		let r = this.#p;
		this.#O && r?.state === "open" && n.some((e) => e.entry_id === r.entryId && e.state === "reachable") && (this.#O = !1, this.#re({
			type: An,
			open: !0
		}));
	}
	#W() {
		this.#m === null && this.isConnected && (this.#m = setTimeout(() => {
			this.#m = null, this.isConnected && (this.#g ? ["failed", "closed"].includes(this.#p?.state) && this.#q() : this.#V());
		}, qn));
	}
	#G(e) {
		this.#d?.entryId !== e && (this.#d = null), this.#o?.some((t) => t.entry_id === e) && (e !== this.#u || this.#d) && (this.#u = e, this.#Z(), this.#q());
	}
	#K(e, t = "push") {
		let n = this.#u === "all" ? this.#x : null;
		this.#x = Qt.includes(e) ? e : $t, this.#u = "all", t === "replace" ? history.replaceState(history.state, "", dn(this.#x)) : t === "push" && n !== this.#x && Y(dn(this.#x)), this.#Z(), this.#q();
	}
	#q() {
		if (this.#u === "all") {
			this.#fe();
			return;
		}
		let e = this.#o?.find((e) => e.entry_id === this.#u), t = this.#p;
		!e || e.state !== "reachable" ? t && (t.state !== "closed" || t.entryId !== e?.entry_id) && this.#Z() : t && t.entryId === e.entry_id && ["opening", "open"].includes(t.state) || (this.#Z(), this.#J(e.entry_id, null, null)), this.#fe();
	}
	#J(e, t, n) {
		let r = this.#t, i = {
			entryId: e,
			token: t,
			url: n,
			state: "opening",
			code: null,
			unsubscribe: null,
			reopen: !!t,
			page: t ? this.#p?.page : void 0
		};
		this.#p = i;
		let a = {
			type: "panel_assistant/embed_session",
			entry_id: e,
			language: r.language,
			theme: r.themes?.darkMode ? "dark" : "light",
			...t ? { resume: t } : {}
		};
		i.unsubscribe = Promise.resolve().then(() => r.connection.subscribeMessage((e) => this.#Y(i, e), a, { resubscribe: !1 })), i.unsubscribe.catch((e) => {
			this.#p === i && (i.state = "failed", i.code = e?.code ?? null, this.#ne(), this.#fe(), this.#W());
		});
	}
	#Y(e, t) {
		if (this.#p === e && t) {
			if (t.kind === "opened") {
				let n = er(t.url);
				if (!n) {
					this.#Z(), this.#p = {
						entryId: e.entryId,
						state: "failed",
						code: null,
						unsubscribe: null
					}, this.#fe(), this.#W();
					return;
				}
				e.token = n, e.url = t.url, e.state = "open";
				let r = this.shadowRoot.querySelector("#frame");
				if (this.#f !== t.url) {
					let t = this.#d?.entryId === e.entryId ? this.#d.suffix : "";
					t && (this.#d = null), this.#f && this.#ne(), this.#te(e, t);
				} else e.reopen && this.#re({
					type: An,
					open: !0
				}), r.dataset.ready !== "true" && this.#ee();
				e.reopen = !1, this.#fe();
			} else t.kind === "closed" && (this.#re({
				type: An,
				closed: !0
			}), this.#Z(), this.#p = {
				entryId: e.entryId,
				state: "closed",
				code: null,
				unsubscribe: null
			}, this.#fe(), this.#W());
		}
	}
	#X() {
		this.isConnected && (this.#H(!1), this.#V(), this.#S.reconnected());
		let e = this.#p;
		this.isConnected && e && ["opening", "open"].includes(e.state) && (this.#ie(!1), this.#re({
			type: An,
			closed: !0
		}), this.#J(e.entryId, e.token, e.url), this.#fe());
	}
	#Z() {
		this.#ie(!0);
		let e = this.#p;
		this.#p = null, e && (e.state = "ended", e.unsubscribe?.then((e) => e()).catch(() => {}), this.#ne());
	}
	#Q(e) {
		let t = this.#p;
		t?.state === "open" && (e === "" || tr.has(e)) && (t.page !== void 0 && e !== t.page && (t.frameHistory = !0, t.anchor = ""), this.#b = t.page = e, history.replaceState(history.state, "", or(t.entryId, e, t.anchor)));
	}
	#$(e, t) {
		let n = this.#p, r = this.shadowRoot.querySelector("#frame");
		setTimeout(() => {
			this.#p !== n || this.shadowRoot.querySelector("#frame") !== r || e() || (n.state = "failed", n.code = null, this.#ne(), this.#fe(), this.#W());
		}, t);
	}
	#ee() {
		let e = this.#j;
		this.#$(() => this.#j > e, Bn);
	}
	#te(e, t) {
		let n = this.shadowRoot.querySelector("#frame");
		delete n.dataset.ready, this.#f = e.url, this.#ee();
		let [r, i = ""] = t.split("#");
		e.page = r, e.anchor = Rn.test(i) ? i : "", n.setAttribute("src", e.url + t);
	}
	#ne() {
		let e = this.shadowRoot.querySelector("#frame");
		delete e.dataset.ready, this.#f = null, this.#A = this.#j = 0, e.removeAttribute("src");
		let t = e.cloneNode();
		t.setAttribute("name", ar()), t.addEventListener("load", this.#T), e.replaceWith(t);
	}
	#re(e) {
		this.shadowRoot.querySelector("#frame").contentWindow?.postMessage(e, "*");
	}
	#ie(e) {
		this.#D++, this.#O = !1;
		let t = [...this.#E.values()];
		if (this.#E.clear(), e) for (let e of t) e.then((e) => e()).catch(() => {});
	}
	#ae(e) {
		let t = this.shadowRoot.querySelector("#frame").contentWindow, n = e.data?.frame, r = this.#p;
		if (!t || e.data?.type !== "panel-assistant-ui" || !n || typeof n != "object") return;
		let i = e.source === null && e.origin === "null" && n.op === "unsubscribe";
		if (e.source !== t && !i) return;
		let a = this.#D, o = (e) => {
			!i && a === this.#D && this.#re({
				type: An,
				frame: e
			});
		}, s = () => o({
			command_id: n.command_id,
			outcome: "failed",
			code: "failed"
		});
		if (r?.state !== "open") {
			s();
			return;
		}
		let c = {
			type: "panel_assistant/ui",
			entry_id: r.entryId,
			request: n
		}, l = this.#t.connection;
		if (n.op === "unsubscribe") {
			let e = this.#E.get(n.args?.subscription);
			this.#E.delete(n.args?.subscription), e?.then((e) => e()).catch(() => {}), o({
				command_id: n.command_id,
				outcome: "applied"
			});
		} else if (n.op === "subscribe") {
			let e = Promise.resolve().then(() => l.subscribeMessage((e) => {
				if (e?.closed === !0) {
					if (this.#E.delete(n.command_id), a !== this.#D) return;
					this.#O = !0, this.#re({
						type: An,
						closed: !0
					});
				} else o(e);
			}, c, { resubscribe: !1 }));
			this.#E.set(n.command_id, e), e.catch(() => {
				this.#E.get(n.command_id) === e && this.#E.delete(n.command_id), s();
			});
		} else {
			let e = null;
			if (n.op === "ha.oauth.start") try {
				e = window.open("", "_blank"), e && (e.opener = null);
			} catch {
				e?.close(), e = null;
			}
			Promise.resolve().then(() => this.#t.callWS(c)).then((t) => {
				if (e && !e.closed) {
					let n;
					try {
						n = new URL(t?.result?.authorization_url);
					} catch {}
					a === this.#D && t?.outcome === "applied" && ["http:", "https:"].includes(n?.protocol) ? e.location.replace(n.href) : e.close();
				}
				o(t);
			}, () => {
				e?.close(), s();
			});
		}
	}
	#oe(e, t, n) {
		clearTimeout(this.#_);
		let r = this.shadowRoot;
		if (r.querySelector("#connection-details").hidden = !e, !e) return;
		let { last_success: i, live_session: o, attempt: c, recovery: l } = e, u = r.querySelector("#connection-poll");
		if (u.textContent = t.connectionNoPoll, i) {
			let e = Date.parse(i), r = new Intl.DateTimeFormat(a(n), {
				dateStyle: "medium",
				timeStyle: "short"
			}).format(e), o = () => {
				u.textContent = s(t.connectionPoll, {
					time: r,
					age: Qn(e, t, n)
				}), this.isConnected && (this.#_ = setTimeout(o, 1e3));
			};
			o();
		}
		r.querySelector("#connection-session").textContent = o ? t.connectionSessionUp : t.connectionSessionDown;
		let d = ({ address: e, outcome: n }) => s(t.connectionAttempt, {
			address: e,
			outcome: t[Yn.get(n)]
		}), f = r.querySelector("#connection-attempt");
		f.textContent = c ? d(c) : t.connectionNoAttempt;
		for (let e of r.querySelectorAll(".connection-alternate")) e.remove();
		for (let e of l) {
			let t = document.createElement("li");
			t.className = "connection-alternate", t.textContent = d(e), f.parentNode.append(t);
		}
	}
	async #se() {
		let e = this.shadowRoot;
		if (!this.isConnected || this.#v || e.querySelector("#open-report").hidden || !this.#u) return;
		let t = {
			entryId: this.#u,
			status: "reportLoading"
		};
		this.#v = t, this.#de(), e.querySelector("#report-dialog").showModal();
		try {
			let e = await this.#t.callWS({
				type: "panel_assistant/sidebar_report",
				entry_id: t.entryId
			});
			if (this.#v !== t) return;
			if (typeof e?.token != "string" || !e.token || typeof e?.report != "string" || !e.report) throw Error("Invalid report preview");
			t.token = e.token, t.text = e.report, t.status = "";
		} catch (e) {
			if (this.#v !== t) return;
			t.status = ["stale_report", "not_available"].includes(e?.code) ? "reportRefresh" : "reportLoadFailed";
		}
		this.#de();
	}
	async #ce() {
		let e = this.#v;
		if (e?.token && e.status !== "reportSending") {
			e.status = "reportSending", e.copyStatus = "", this.#de();
			try {
				let t = await this.#t.callWS({
					type: "panel_assistant/sidebar_report/send",
					entry_id: e.entryId,
					token: e.token
				});
				if (this.#v !== e) return;
				if (!/^PA-[1-9][0-9]{5}$/.test(t?.reference)) throw Error("Invalid report reference");
				e.reference = t.reference, e.token = null, e.status = "reportSent";
			} catch (t) {
				if (this.#v !== e) return;
				["stale_report", "not_available"].includes(t?.code) ? (e.token = null, e.status = "reportRefresh") : e.status = "reportSendFailed";
			}
			this.#de(), e.reference && this.shadowRoot.querySelector("#report-reference").focus();
		}
	}
	async #le(e) {
		let t = this.#v, n = this.shadowRoot.querySelector(e);
		if (t && n.value) {
			try {
				if (await navigator.clipboard.writeText(n.value), this.#v !== t) return;
				t.copyStatus = "reportCopied";
			} catch {
				if (this.#v !== t) return;
				n.focus(), n.select(), t.copyStatus = "reportSelected";
			}
			this.#de();
		}
	}
	#ue() {
		if (!this.#v) return;
		this.#v = null;
		let e = this.shadowRoot;
		e.querySelector("#report-dialog").close(), e.querySelector("#report-text").value = "", e.querySelector("#report-reference").value = "";
	}
	#de() {
		let e = this.#v;
		if (!e) return;
		let t = this.shadowRoot, n = this.#e, r = e.status === "reportSending", i = t.querySelector("#report-text");
		i.value !== (e.text ?? "") && (i.value = e.text ?? "");
		let a = t.querySelector("#report-reference");
		a.value !== (e.reference ?? "") && (a.value = e.reference ?? ""), t.querySelector("#report-preview").hidden = !e.text, t.querySelector("#report-result").hidden = !e.reference;
		let o = t.querySelector("#report-status"), s = t.querySelector("#report-copy-status"), c = n[e.status] ?? "", l = n[e.copyStatus] ?? "";
		o.textContent !== c && (o.textContent = c), s.textContent !== l && (s.textContent = l), t.querySelector("#close-report").disabled = r, t.querySelector("#send-report").disabled = r || !e.token, t.querySelector("#send-report").hidden = !!e.reference;
	}
	#fe() {
		let e = this.shadowRoot, t = this.#t?.language;
		this.isConnected && this.setAttribute?.("lang", a(t));
		let n = this.#e;
		for (let t of e.querySelectorAll("[data-message]")) t.textContent = n[t.dataset.message];
		for (let [t, r] of [
			["menu", "menu"],
			["overflow", "more"],
			["settings", "integrationSettings"],
			["github", "github"],
			["device", "device"],
			["add", "addPanel"]
		]) e.querySelector(`#${t}`).setAttribute("aria-label", n[r]), e.querySelector(`#${t}`).setAttribute("title", n[r]);
		e.querySelector("#frame").setAttribute("title", n.frameTitle), e.querySelector("#version").textContent = h(this.#n?.config, t);
		let r = e.querySelector("#panels"), i = this.#R() ? this.#o ?? [] : [], c = JSON.stringify([i.map(({ entry_id: e, title: t, state: n, reason: r }) => [
			e,
			t,
			n,
			r
		]), a(t)]);
		if (c !== this.#l) {
			this.#l = c, r.replaceChildren();
			let n = o("allPanels", t);
			e.querySelector("#empty-backups").textContent = n.tabBackups;
			let a = document.createElement("option");
			a.value = "all", a.textContent = n.allPanels;
			let l = document.createElement("optgroup");
			l.setAttribute("label", n.panelsGroup), r.append(a), r.append(l);
			for (let e of i) {
				let n = document.createElement("option");
				n.value = e.entry_id, n.textContent = e.state === "reachable" ? e.title : e.state === "restarting" ? `${e.title} · ${s(this.#e.restarting, { reason: o("sidebarReason", t)[e.reason] })}` : `${e.title} (${this.#e[e.state]})`, l.append(n);
			}
		}
		r.value = this.#u ?? "", e.querySelector("#picker").hidden = i.length === 0;
		let l = i.find((e) => e.entry_id === this.#u), u = e.querySelector("#device");
		u.hidden = !l?.device_id, l?.device_id && u.setAttribute("href", `/config/devices/device/${encodeURIComponent(l.device_id)}`);
		let d = this.#p, f = e.querySelector("#frame"), p = this.#s === "empty" && this.#x === "backups" && this.#u === "all", m = "", g = !1;
		this.#R() ? this.#s === "loading" ? g = !0 : this.#s !== "ready" && !p ? m = this.#s : this.#u === "all" ? m = "all" : d?.state === "closed" && d.entryId === l?.entry_id ? m = "closed" : l?.state === "restarting" ? m = "restarting" : l?.state === "unreachable" ? m = "unreachableBody" : l?.state === "not_loaded" ? m = "notLoadedBody" : d?.state === "failed" ? m = d.code === "not_loaded" ? "notLoadedBody" : "failed" : f.dataset.ready !== "true" && (g = !0) : m = "admin";
		let _ = m === "all";
		_ ? (this.#S.show(this.#x), m = "") : this.#S.hide(), e.querySelector("#empty-backups").hidden = m !== "empty";
		let v = e.querySelector("#status");
		v.textContent = m === "restarting" ? s(this.#e.restarting, { reason: o("sidebarReason", t)[l.reason] }) : m ? this.#e[m] : "";
		let y = [
			"unreachableBody",
			"notLoadedBody",
			"failed",
			"closed"
		].includes(m);
		e.querySelector("#failure").hidden = !y;
		let b = m === "unreachableBody" || m === "closed" || m === "failed" && d?.code === "panel_unavailable";
		this.#oe(b ? l?.connection : void 0, n, t), e.querySelector("#open-report").hidden = !b || !l, this.#v && this.#v.entryId !== l?.entry_id && this.#ue(), this.#de(), e.querySelector("#failure-status").textContent = y ? v.textContent : "", e.querySelector("#next-step").textContent = y ? this.#e[{
			unreachableBody: "unreachableNext",
			notLoadedBody: "notLoadedNext",
			failed: "failedNext",
			closed: "closedNext"
		}[m]] : "", e.querySelector("#failure-pill").textContent = y ? this.#e[{
			unreachableBody: "pillUnreachable",
			notLoadedBody: "pillNotLoaded",
			failed: "pillRetrying",
			closed: "pillClosed"
		}[m]] : "", v.hidden = !m || y || m === "restarting";
		let x = e.querySelector("#loading"), S = m === "restarting";
		x.hidden = !g && !S;
		let C = e.querySelector("#loading-text");
		C.hidden = !l, (g || S) && (C.textContent = S ? v.textContent : l ? rr(l.title, t) : ""), e.querySelector("#loading-hint").textContent = l && (g || S) ? n.restartingNext : n.loadingHint, e.querySelector("#loading-pill").textContent = S ? o("sidebarReason", t)[l.reason] : n.pillOpening, f.hidden = _ || !!m || g || f.dataset.ready !== "true";
	}
};
customElements.get("panel-assistant-sidebar") || customElements.define("panel-assistant-sidebar", sr);
// src/display-provisioning.mjs
function cr(e) {
	if (typeof e != "object" || !e) return null;
	let { density: t, font_scale: n } = e;
	return !(t === null || Number.isInteger(t) && t >= 80 && t <= 640) || !(n === null || typeof n == "number" && n >= .5 && n <= 1.5) || t === null && n === null ? null : Object.freeze({
		density: t,
		fontScale: n
	});
}
// src/app-identity.mjs
var lr = "io.panelassistant.android";
Object.freeze(["io.panelassistant.android.install.v1", "io.github.maxlyth.hapaneld.install.v1"]), Object.freeze(["io.panelassistant.android.buildfeed.v1", "io.github.maxlyth.hapaneld.buildfeed.v1"]);
var ur = "io.panelassistant.android/io.github.maxlyth.hapaneld.MainActivity", X = "io.panelassistant.android/io.panelassistant.android.MainActivity";
Object.freeze({ [lr]: Object.freeze([ur, X]) }), Object.freeze({
	[ur]: "io.panelassistant.android/io.github.maxlyth.hapaneld.DashboardActivity",
	[X]: "io.panelassistant.android/io.panelassistant.android.DashboardActivity"
}), Object.freeze({
	[ur]: Object.freeze(["io.panelassistant.android/io.github.maxlyth.hapaneld.DashboardActivity"]),
	[X]: Object.freeze(["io.panelassistant.android/.DashboardActivity", "io.panelassistant.android/io.panelassistant.android.DashboardActivity"])
});
var dr = Object.freeze({
	[ur]: "io.panelassistant.android/io.github.maxlyth.hapaneld.input.PanelAccessibilityService",
	[X]: "io.panelassistant.android/io.panelassistant.android.input.PanelAccessibilityService"
});
Object.freeze({
	[ur]: Object.freeze(["io.panelassistant.android/io.github.maxlyth.hapaneld.input.PanelAccessibilityService"]),
	[X]: Object.freeze(["io.panelassistant.android/.input.PanelAccessibilityService", "io.panelassistant.android/io.panelassistant.android.input.PanelAccessibilityService"])
}), Object.freeze({ [X]: Object.freeze([dr[ur]]) });
var fr = 262144, pr = 2147483647, mr = /^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$/, hr = /^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)-(?:rc|preview)[1-9][0-9]*$/, gr = /^build-([1-9][0-9]{0,9})(-successor)?$/, _r = (e, t) => typeof t == "string" && t.length <= 64 && e.exec(t)?.[0] === t, vr = (e) => _r(mr, e), yr = (e) => _r(hr, e), br = (e) => vr(e) || yr(e);
function xr(e) {
	if (!_r(gr, e)) return null;
	let t = Number(gr.exec(e)[1]);
	return t <= pr ? t : null;
}
var Sr = (e) => xr(e) !== null, Cr = (e) => Array.from(new Uint8Array(e), (e) => e.toString(16).padStart(2, "0")).join(""), wr = (e = crypto) => Cr(e.getRandomValues(/* @__PURE__ */ new Uint8Array(16))), Z = (e, t) => typeof t == "string" && e.exec(t)?.[0] === t, Q = (e, t) => typeof e == "object" && !!e && !Array.isArray(e) && Object.keys(e).length === t.length && t.every((t) => Object.hasOwn(e, t)), Tr = "/api/panel_assistant/usb/release", Er = "/api/panel_assistant/usb/handover", Dr = "/api/panel_assistant/usb/adb_key", Or = 35e3, kr = /(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?::[1-9][0-9]{0,4})?/, Ar = /[a-z_]{1,48}/, jr = 67108864, Mr = 18e5, Nr = [
	"id",
	"tag",
	"checksum",
	"checksum_signature",
	"descriptor",
	"descriptor_signature",
	"apk_size",
	"apk_sha256"
], Pr = [
	"id",
	"tag",
	"feed",
	"feed_signature",
	"apk_size",
	"apk_sha256"
], Fr = 8192, Ir = Math.ceil(fr / 3) * 4 + Fr, Lr = class extends Error {
	constructor(e) {
		super(e), this.name = "HandoffError", this.code = e;
	}
};
function $(e, t = "invalid_response") {
	if (!e) throw new Lr(t);
}
function Rr(e, t, n = !1) {
	$(typeof e == "string" && e.length <= Math.ceil(t / 3) * 4 && Z(/(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?/, e));
	let r = atob(e);
	return $(btoa(r) === e && r.length > 0 && (n ? r.length === t : r.length <= t)), Uint8Array.from(r, (e) => e.charCodeAt(0));
}
async function zr(e, t, n, r = null) {
	$(e.status === 200 && !e.redirected && e.body);
	let i = e.headers.get("content-length");
	if (i !== null) {
		$(Z(/0|[1-9][0-9]*/, i));
		let e = Number(i);
		$(Number.isSafeInteger(e) && e <= t && (r === null || e === r));
	}
	let a = e.body.getReader(), o = () => {
		a.cancel().catch(() => {});
	};
	n.addEventListener("abort", o, { once: !0 });
	let s = [], c = 0;
	try {
		for (;;) {
			$(!n.aborted, "cancelled");
			let e = await a.read();
			if ($(!n.aborted, "cancelled"), e.done) break;
			c += e.value.byteLength, $(c <= t && (r === null || c <= r)), s.push(e.value);
		}
		return $(c > 0 && (i === null || c === Number(i)) && (r === null || c === r)), new Blob(s);
	} finally {
		n.removeEventListener("abort", o), o(), a.releaseLock();
	}
}
function Br(e, t, { rcTag: n = null, language: r = e?.language, onState: i = () => {}, windowObject: o = window, timeoutMs: s = 3e5 } = {}) {
	let c, l, u = new Promise((e, t) => {
		c = e, l = t;
	}), d = new AbortController(), f = !1, p, m, h, g, _ = !1, v = !1, y, b, x, S, C = !1, w = () => {
		clearInterval(x), clearTimeout(S), y = void 0, o.removeEventListener("message", ee);
	}, T = (e) => {
		try {
			i(e);
		} catch {}
	}, E = (e = null) => {
		f || (f = !0, d.abort(), clearTimeout(m), T(e ?? "verified"), e ? (w(), l(new Lr(e))) : (x = setInterval(() => {
			p.closed && w();
		}, 2e3), S = setTimeout(w, Mr), c()));
	};
	async function D() {
		try {
			T("preparing"), $(!f, "cancelled");
			let t = await e.fetchWithAuth(Tr, {
				method: "POST",
				headers: { "Content-Type": "application/json" },
				body: JSON.stringify(n === null ? {} : { release_candidate: n }),
				redirect: "error",
				signal: d.signal
			});
			$(!f, "cancelled"), $(t.headers.get("content-type")?.split(";")[0].trim() === "application/json");
			let r = await zr(t, Ir, d.signal), i;
			try {
				i = JSON.parse(await r.text());
			} catch {
				throw new Lr("invalid_response");
			}
			let a = Sr(i?.tag);
			$(a || r.size <= Fr), $(!f, "cancelled"), $(Q(i, a ? Pr : Nr) && Z(/[0-9a-f]{32}/, i.id) && typeof i.tag == "string" && i.tag.length <= 64 && (n === null ? br(i.tag) || Sr(i.tag) : i.tag === n) && Z(/[0-9a-f]{64}/, i.apk_sha256) && Number.isSafeInteger(i.apk_size) && i.apk_size > 0 && i.apk_size <= jr);
			let o = a ? {
				tag: i.tag,
				feed: Rr(i.feed, fr),
				feedSignature: Rr(i.feed_signature, 256, !0)
			} : {
				tag: i.tag,
				checksum: Rr(i.checksum, 512),
				checksumSignature: Rr(i.checksum_signature, 256, !0),
				descriptor: Rr(i.descriptor, 4096),
				descriptorSignature: Rr(i.descriptor_signature, 256, !0)
			};
			T("downloading"), $(!f, "cancelled");
			let s = await e.fetchWithAuth(`${Tr}/${i.id}/apk`, {
				method: "GET",
				redirect: "error",
				signal: d.signal
			});
			$(!f, "cancelled");
			let c = await zr(s, jr, d.signal, i.apk_size);
			$(!f && !p.closed, "window_closed"), v = !0, b = i.apk_sha256, y = {
				type: "ha-paneld/usb-bundle",
				nonce: g,
				bundle: o,
				apk: c
			}, p.postMessage(y, h), T("verifying");
		} catch (e) {
			E(e instanceof Lr ? e.code : "delivery_failed");
		}
	}
	async function O(t) {
		if (!f || !y || p.closed || !Q(t, [
			"type",
			"nonce",
			"requestId",
			"tag",
			"apkSha256"
		]) || !Z(/[0-9a-f]{32}/, t.requestId)) return;
		let r = !1;
		try {
			$(t.tag === y.bundle.tag && t.apkSha256 === b);
			let i = AbortSignal.timeout(Math.min(s, 1e4)), a = await e.fetchWithAuth(Tr, {
				method: "POST",
				headers: { "Content-Type": "application/json" },
				body: JSON.stringify(n === null ? {} : { release_candidate: n }),
				redirect: "error",
				signal: i
			});
			$(a.headers.get("content-type")?.split(";")[0].trim() === "application/json");
			let o = JSON.parse(await (await zr(a, Sr(t.tag) ? Ir : Fr, i)).text());
			$(Q(o, Sr(t.tag) ? Pr : Nr) && Z(/[0-9a-f]{32}/, o.id) && o.tag === t.tag && o.apk_sha256 === t.apkSha256 && o.apk_size === y.apk.size), r = !0;
		} catch {}
		if (y && !p.closed) try {
			p.postMessage({
				type: "ha-paneld/usb-admission-result",
				nonce: g,
				requestId: t.requestId,
				tag: t.tag,
				apkSha256: t.apkSha256,
				admitted: r
			}, h);
		} catch {}
	}
	async function k(t) {
		if (C || !f || !y || p.closed || !Q(t, [
			"type",
			"nonce",
			"address"
		]) || !Z(kr, t.address) || Number(t.address.split(":")[1] ?? 8888) > 65535) return;
		C = !0;
		let n = (e, t = {}) => {
			try {
				p.closed || p.postMessage({
					type: e,
					nonce: g,
					...t
				}, h);
			} catch {}
		};
		n("ha-paneld/usb-handover-accepted");
		let r, i = null, a;
		try {
			let n = await e.fetchWithAuth(Er, {
				method: "POST",
				headers: { "Content-Type": "application/json" },
				body: JSON.stringify({ address: t.address }),
				redirect: "error",
				signal: AbortSignal.timeout(Or)
			}), o = await n.json().catch(() => null), s = n.status === 200 ? o?.outcome : o?.error;
			r = Z(Ar, s) ? s : `http_${n.status}`, n.status === 200 && (i = cr(o?.display)), n.status === 200 && o?.registration === "added_to_another_home_assistant" && (a = o.registration);
		} catch {
			r = "request_failed";
		} finally {
			C = !1;
		}
		n("ha-paneld/usb-handover-result", {
			outcome: r,
			...i ? { display: {
				density: i.density,
				font_scale: i.fontScale
			} } : {},
			...a ? { registration: a } : {}
		}), T("installed");
	}
	async function A() {
		let t = null;
		try {
			let n = await e.fetchWithAuth(Dr, {
				method: "GET",
				redirect: "error",
				signal: AbortSignal.timeout(Math.min(s, 1e4))
			}), r = n.status === 200 ? await n.json() : null;
			typeof r?.public_key == "string" && r.public_key.length <= 1024 && (t = r.public_key);
		} catch {}
		if (y && !p.closed) try {
			p.postMessage({
				type: "ha-paneld/usb-adb-key-result",
				nonce: g,
				key: t
			}, h);
		} catch {}
	}
	function ee(e) {
		e.source === p && e.origin === h && (e.data?.type === "ha-paneld/usb-adb-key" && e.data.nonce === g && Q(e.data, ["type", "nonce"]) ? f && A() : e.data?.type === "ha-paneld/usb-admission" && e.data.nonce === g ? O(e.data) : e.data?.type === "ha-paneld/usb-handover" && e.data.nonce === g ? k(e.data) : Q(e.data, ["type", "nonce"]) && e.data.nonce === g && (e.data.type === "ha-paneld/usb-ready" ? !_ && !f ? (_ = !0, D()) : y && !p.closed && p.postMessage(y, h) : f || (e.data.type === "ha-paneld/usb-verified" && v ? E() : e.data.type === "ha-paneld/usb-error" && E("verification_failed"))));
	}
	try {
		$(e && typeof e.fetchWithAuth == "function" && (n === null || br(n) || Sr(n)) && Number.isSafeInteger(s) && s > 0 && s <= 3e5, "invalid_request");
		let i = new URL(t);
		$(!i.username && !i.password && !i.hash && (i.protocol === "https:" || i.protocol === "http:" && [
			"localhost",
			"127.0.0.1",
			"[::1]"
		].includes(i.hostname)), "invalid_destination"), i.searchParams.set("lang", a(r)), h = i.origin, g = wr(o.crypto), i.hash = new URLSearchParams({
			ha_origin: o.location.origin,
			nonce: g,
			rc: n ?? ""
		}).toString(), o.addEventListener("message", ee), p = o.open(i.href, "_blank"), $(p, "popup_blocked"), m = setTimeout(() => E("timeout"), s), T("waiting");
	} catch (e) {
		E(e instanceof Lr ? e.code : "invalid_request");
	}
	return {
		completion: u,
		cancel: () => {
			E("cancelled"), w();
		}
	};
}
// src/release-catalog.mjs
var Vr = 30, Hr = 500, Ur = 131072;
function Wr(e) {
	if (!e) throw Error("Invalid release catalogue");
}
var Gr = 128, Kr = (e) => Sr(e.tag) && typeof e.prerelease == "boolean" && typeof e.name == "string" && e.name.length > 0 && e.name.length <= Gr;
function qr(e) {
	Wr(Q(e, ["releases"]) && Array.isArray(e.releases) && e.releases.length <= 530);
	let t = /* @__PURE__ */ new Set(), n = 0, r = 0;
	return Object.freeze(e.releases.map((e) => Q(e, [
		"tag",
		"prerelease",
		"name"
	]) ? (Wr(Kr(e) && !t.has(e.tag) && ++r <= Hr), t.add(e.tag), Object.freeze({
		tag: e.tag,
		prerelease: e.prerelease,
		name: e.name
	})) : (Wr(Q(e, ["tag", "prerelease"]) && typeof e.prerelease == "boolean" && (e.prerelease ? yr(e.tag) : vr(e.tag)) && !t.has(e.tag) && ++n <= Vr), t.add(e.tag), Object.freeze({
		tag: e.tag,
		prerelease: e.prerelease
	}))));
}
async function Jr(e, { signal: t, timeoutMs: n = 725e3 } = {}) {
	let r = new AbortController(), i = () => r.abort();
	t?.addEventListener("abort", i, { once: !0 }), t?.aborted && i();
	let a = setTimeout(i, n), o, s = new Promise((e, t) => {
		o = () => t(/* @__PURE__ */ Error("Release catalogue cancelled"));
	});
	r.signal.addEventListener("abort", o, { once: !0 });
	try {
		return Wr(!r.signal.aborted), await Promise.race([s, (async () => {
			let t = await e.fetchWithAuth("/api/panel_assistant/usb/releases", {
				method: "GET",
				redirect: "error",
				signal: r.signal
			});
			Wr(t.headers.get("content-type")?.split(";")[0].trim() === "application/json");
			let n = await zr(t, Ur, r.signal);
			return qr(JSON.parse(await n.text()));
		})()]);
	} finally {
		clearTimeout(a), t?.removeEventListener("abort", i), r.signal.removeEventListener("abort", o), r.abort();
	}
}
// src/ha-install-panel.mjs
var Yr = class extends HTMLElement {
	#e;
	get #t() {
		return o("haInstall", this.#e?.language);
	}
	#n;
	#r;
	#i;
	#a;
	#o;
	#s = "ready";
	#c;
	#l = "loading";
	#u = [];
	constructor() {
		super(), this.attachShadow({ mode: "open" }), this.shadowRoot.innerHTML = `<style>${f(`${b}
      :host{display:block;min-height:100%;background:var(--bg);padding:24px 16px;${p}}
      #release{border:0;padding:0;margin:14px 0;min-width:0}
      #release legend{font-size:.92rem;font-weight:600;margin-bottom:5px}
    `)}</style><main class="wiz">
      ${g}
      <ol id="journey" class="wiz-dots">${v(0)}</ol>
      <section class="wiz-step"><div class="card">
        <h2 data-message="title"></h2>
        <p class="wiz-lead" data-message="introduction"></p>
        <details id="versions"><summary data-message="otherVersions"></summary>
        <fieldset id="release" aria-describedby="catalog-status"><legend id="release-label" data-message="release"></legend><select id="release-choices" aria-labelledby="release-label"></select></fieldset></details>
        <p id="catalog-status" role="status" aria-live="polite"></p>
        <button id="retry" class="pbtn wiz-secondary" data-message="retry"></button>
        <p id="selected-release" role="status" aria-live="polite"><span id="selected-release-label"></span>: <strong id="selected-release-version"></strong></p>
        <button id="start" class="pbtn primary wiz-primary" data-message="start"></button>
        <p id="status" role="status" aria-live="polite"></p>
        <button id="cancel" class="pbtn wiz-secondary" data-message="cancel"></button>
      </div></section>
    </main>`;
		for (let e of this.shadowRoot.querySelectorAll("[data-message]")) e.textContent = this.#t[e.dataset.message];
		this.shadowRoot.querySelector("#start").addEventListener("click", () => this.#p()), this.shadowRoot.querySelector("#cancel").addEventListener("click", () => this.#a?.cancel()), this.shadowRoot.querySelector("#retry").addEventListener("click", () => this.#d()), this.shadowRoot.querySelector("#release").addEventListener("change", () => this.#f()), this.#f();
	}
	set hass(e) {
		let t = this.#e?.user?.id !== e?.user?.id || this.#e?.user?.is_admin !== e?.user?.is_admin || this.#e?.connection !== e?.connection || this.#e?.auth !== e?.auth, n = this.#e?.language !== e?.language;
		this.#e = e;
		let r = e?.themes?.darkMode;
		typeof r == "boolean" && this.setAttribute?.("theme", r ? "dark" : "light"), t && (this.#a?.cancel(), this.#d()), (t || n) && this.#f();
	}
	set panel(e) {
		let t = this.#n?.config?.installer_url !== e?.config?.installer_url;
		t && this.#a?.cancel(), this.#n = e, t && this.#d(), this.#f();
	}
	connectedCallback() {
		this.#d();
	}
	disconnectedCallback() {
		this.#a?.cancel(), this.#o?.cancel(), this.#o = void 0, this.#c?.abort(), this.#c = void 0;
	}
	async #d() {
		if (this.#r = void 0, this.#i = void 0, this.#c?.abort(), this.#c = void 0, this.#u = [], this.#l = "loading", this.shadowRoot.querySelector("#release-choices").replaceChildren(), this.#f(), !this.isConnected || this.#e?.user?.is_admin !== !0 || !this.#n?.config?.installer_url) return;
		let e = this.#n.config.installer_url;
		this.#r = e;
		let t = Promise.resolve(this.#e.callWS?.({ type: "panel_assistant/installer_url" }));
		this.#i = t, t.then((e) => {
			this.#i === t && typeof e?.url == "string" && e.url && (this.#r = e.url);
		}, () => {}).finally(() => {
			this.#i === t && (this.#i = void 0, this.#f());
		});
		let n = new AbortController();
		this.#c = n;
		try {
			let e = await Jr(this.#e, { signal: n.signal });
			if (this.#c !== n) return;
			this.#u = e, this.#l = e.length ? "ready" : "empty";
			let t = this.shadowRoot.querySelector("#release-choices");
			for (let n of [null, ...e]) {
				let e = document.createElement("option");
				e.value = n?.tag ?? "", t.append(e);
			}
		} catch {
			if (this.#c !== n) return;
			this.#l = "catalogError";
		} finally {
			this.#c === n && (this.#c = void 0, this.#f());
		}
	}
	#f() {
		let e = this.shadowRoot, t = this.#e?.language;
		this.isConnected && this.setAttribute?.("lang", a(t));
		for (let t of e.querySelectorAll("[data-message]")) t.textContent = this.#t[t.dataset.message];
		e.querySelector("#brand-version").textContent = h(this.#n?.config, t);
		let n = e.querySelector("#journey");
		n.setAttribute("aria-label", o("installer", t).progress), y(n, 0, document, t);
		let r = e.querySelector("#release-choices").children;
		if (r.length) {
			r[0].textContent = this.#t.choose;
			for (let [e, t] of this.#u.entries()) {
				let n = t.name ? this.#t.devBuild : t.prerelease ? this.#t.testing : "", i = t.name?.replace(/^(\S+) build ([1-9]\d*)$/, "$1 #$2") ?? t.tag.replace(/^v/, "");
				r[e + 1].textContent = `${i}${n ? ` (${n})` : ""}`;
			}
		}
		let i = this.#e?.user?.is_admin === !0, s = typeof this.#n?.config?.installer_url == "string" && this.#n.config.installer_url.length > 0, c = this.shadowRoot.querySelector("#release-choices").value, l = c === "" ? this.#u[0] : this.#u.find((e) => e.tag === c), u = this.#s === "installed", d = e.querySelector("#selected-release");
		d.hidden = u || !i || !s || !l, e.querySelector("#selected-release-label").textContent = c === "" ? this.#t.choose : this.#t.release, e.querySelector("#selected-release-version").textContent = l ? l.name ?? l.tag.replace(/^v/, "") : "", this.shadowRoot.querySelector("#start").hidden = u, this.shadowRoot.querySelector("#versions").hidden = u, this.shadowRoot.querySelector("#start").disabled = !i || !s || !!this.#a || !l || !!this.#i, this.shadowRoot.querySelector("#cancel").disabled = !this.#a, this.shadowRoot.querySelector("#release").disabled = !!this.#a || this.#l !== "ready";
		let f = this.shadowRoot.querySelector("#catalog-status");
		f.textContent = i && s && this.#l !== "ready" ? this.#t[this.#l] : "", f.hidden = !f.textContent, this.shadowRoot.querySelector("#retry").hidden = !i || !s || !["catalogError", "empty"].includes(this.#l), this.shadowRoot.querySelector("#cancel").hidden = !this.#a;
		let p = i ? s ? this.#s : "unavailable" : "admin", m = this.shadowRoot.querySelector("#status");
		m.textContent = Object.hasOwn(this.#t, p) ? this.#t[p] : this.#t.failed, m.hidden = !m.textContent;
	}
	#p() {
		if (this.#a || this.#e?.user?.is_admin !== !0) return;
		let e = this.shadowRoot.querySelector("#release-choices").value;
		if (!(e === "" ? this.#u[0] : this.#u.find((t) => t.tag === e)) || !this.isConnected || this.#i) return;
		this.#o?.cancel(), this.#o = void 0;
		let t;
		t = Br(this.#e, this.#r ?? this.#n?.config?.installer_url, {
			rcTag: e || null,
			language: a(this.#e?.language),
			onState: (e) => {
				t && t !== this.#a && t !== this.#o || (this.#s = e, this.#f());
			}
		}), this.#a = t, this.#f(), t.completion.then(() => {
			this.#a === t && (this.#o = t);
		}, () => {}).finally(() => {
			this.#a === t && (this.#a = void 0), this.#f();
		});
	}
};
customElements.get("panel-assistant-usb-install") || customElements.define("panel-assistant-usb-install", Yr);
