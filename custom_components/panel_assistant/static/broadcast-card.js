// src/translations/index.mjs
var e = Object.freeze({
	en: { broadcast: {
		heading: "Panel Assistant Broadcast",
		description: "Hold a button and speak to the panels in your home.",
		rooms: "Areas",
		panels: "{count} panels",
		"panels.few": "{count} panels",
		"panels.many": "{count} panels",
		panelsOne: "{count} panel",
		noRooms: "There are no panels to broadcast to yet.",
		noneShown: "The areas chosen for this card have no other panels.",
		roomsFailed: "The areas could not be loaded. Press the button to try again.",
		pickRoom: "Choose at least one area first.",
		idle: "Hold to talk",
		starting: "Starting…",
		live: "Speak now",
		finishing: "Finishing…",
		needsHttps: "The microphone only works when Home Assistant is opened over HTTPS.",
		panelApp: "Sending from this panel is not available yet.",
		panelBusy: "This panel's speaker or microphone is in use. Try again in a moment.",
		panelMuted: "This panel's microphone is muted.",
		microphoneFailed: "The microphone could not be used. Check that one is connected and that this browser is allowed to use it.",
		nothingSent: "Nothing was sent. Keep holding the button while you speak.",
		startFailed: "The broadcast could not start. Try again.",
		connectionLost: "The connection to Home Assistant was lost. Try again when it is back.",
		limitReached: "The {seconds}-second limit was reached.",
		noResult: "No result came back from the panels.",
		call: "Call",
		calling: "Calling…",
		connecting: "Connecting…",
		talking: "In a call",
		cancelCall: "Cancel",
		hangUp: "Hang up",
		callBusy: "This panel is already in a call.",
		callFailed: "The call could not connect. Try again.",
		callLost: "The call was cut off.",
		result: "{room}: {result}",
		resultPlayed: "Played",
		resultSent: "Sent",
		resultMuted: "Muted",
		resultOffline: "Offline",
		resultInterrupted: "Interrupted",
		resultFailed: "Did not play",
		ringing: "Ringing…",
		resultEnded: "Call ended",
		resultDeclined: "Declined",
		resultNoAnswer: "No answer",
		resultBusy: "Busy",
		resultUnsupported: "App update needed",
		shownAreas: "Areas on this card",
		shownAreasHelp: "Leave empty to show every area with a panel.",
		compact: "Compact",
		compactHelp: "When the card shows only one area, put it and both buttons on one line.",
		iconsOnly: "Icons only",
		iconsOnlyHelp: "Show both buttons as icons beside the title to make the card shorter."
	} },
	cs: { broadcast: {
		heading: "Panel Assistant Hlášení",
		description: "Podržte tlačítko a promluvte k lidem u panelů ve vaší domácnosti.",
		rooms: "Místnosti",
		panels: "Panely: {count}",
		"panels.few": "{count} panely",
		panelsOne: "{count} panel",
		noRooms: "Zatím nejsou k dispozici žádné panely pro hlášení.",
		noneShown: "V oblastech vybraných pro tuto kartu nejsou další panely.",
		roomsFailed: "Místnosti se nepodařilo načíst. Stisknutím tlačítka to zkuste znovu.",
		pickRoom: "Nejprve vyberte alespoň jednu místnost.",
		idle: "Podržte a mluvte",
		starting: "Spouštění…",
		live: "Teď mluvte",
		finishing: "Dokončování…",
		needsHttps: "Mikrofon funguje, jen když otevřete Home Assistant přes HTTPS.",
		panelApp: "Z tohoto panelu zatím nelze odesílat hlášení.",
		panelBusy: "Reproduktor nebo mikrofon tohoto panelu se používá. Zkuste to znovu za chvíli.",
		panelMuted: "Mikrofon tohoto panelu je ztlumený.",
		microphoneFailed: "Mikrofon se nepodařilo použít. Ověřte, že je připojený a tento prohlížeč má oprávnění ho používat.",
		nothingSent: "Nic se neodeslalo. Při mluvení držte tlačítko stisknuté.",
		startFailed: "Hlášení se nepodařilo spustit. Zkuste to znovu.",
		connectionLost: "Spojení s Home Assistant se přerušilo. Až se obnoví, zkuste to znovu.",
		limitReached: "Vypršel časový limit ({seconds} s).",
		noResult: "Z místností nepřišel žádný výsledek.",
		call: "Zavolat",
		calling: "Volání…",
		connecting: "Připojování…",
		talking: "Probíhá hovor",
		cancelCall: "Zrušit",
		hangUp: "Zavěsit",
		callBusy: "Na tomto panelu už probíhá hovor.",
		callFailed: "Hovor se nepodařilo spojit. Zkuste to znovu.",
		callLost: "Hovor byl přerušen.",
		result: "{room}: {result}",
		resultPlayed: "Přehráno",
		resultSent: "Odesláno",
		resultMuted: "Ztlumeno",
		resultOffline: "Offline",
		resultInterrupted: "Přerušeno",
		resultFailed: "Nepřehrálo se",
		ringing: "Vyzvánění…",
		resultEnded: "Hovor skončil",
		resultDeclined: "Odmítnuto",
		resultNoAnswer: "Bez odpovědi",
		resultBusy: "Obsazeno",
		resultUnsupported: "Je nutné aktualizovat aplikaci",
		shownAreas: "Oblasti na této kartě",
		shownAreasHelp: "Pro zobrazení všech oblastí s panelem nechte pole prázdné.",
		compact: "Kompaktní zobrazení",
		compactHelp: "Pokud karta zobrazuje pouze jednu oblast, zobrazit ji i obě tlačítka na jednom řádku.",
		iconsOnly: "Pouze ikony",
		iconsOnlyHelp: "Zobrazit obě tlačítka jako ikony vedle názvu, aby byla karta nižší."
	} },
	da: { broadcast: {
		heading: "Panel Assistant Fællesbesked",
		description: "Hold en knap nede, og tal til panelerne i dit hjem.",
		rooms: "Rum",
		panels: "{count} paneler",
		panelsOne: "{count} panel",
		noRooms: "Der er endnu ingen paneler at sende fællesbeskeder til.",
		noneShown: "Ingen andre paneler i de områder, der er valgt til dette kort.",
		roomsFailed: "Rummene kunne ikke indlæses. Tryk på knappen for at prøve igen.",
		pickRoom: "Vælg mindst ét rum først.",
		idle: "Hold nede for at tale",
		starting: "Starter …",
		live: "Tal nu",
		finishing: "Afslutter …",
		needsHttps: "Mikrofonen virker kun, når Home Assistant åbnes via HTTPS.",
		panelApp: "Det er endnu ikke muligt at sende fra dette panel.",
		panelBusy: "Panelets højttaler eller mikrofon er i brug. Prøv igen om lidt.",
		panelMuted: "Panelets mikrofon er slået fra.",
		microphoneFailed: "Mikrofonen kunne ikke bruges. Tjek, at der er tilsluttet en mikrofon, og at browseren har tilladelse til at bruge den.",
		nothingSent: "Der blev ikke sendt noget. Hold knappen nede, mens du taler.",
		startFailed: "Udsendelsen kunne ikke starte. Prøv igen.",
		connectionLost: "Forbindelsen til Home Assistant blev afbrudt. Prøv igen, når forbindelsen er tilbage.",
		limitReached: "Tidsgrænsen på {seconds} sekunder er nået.",
		noResult: "Der kom ingen resultater fra rummene.",
		call: "Ring op",
		calling: "Ringer op…",
		connecting: "Opretter forbindelse…",
		talking: "I samtale",
		cancelCall: "Annuller",
		hangUp: "Læg på",
		callBusy: "Dette panel er allerede i en samtale.",
		callFailed: "Der kunne ikke oprettes forbindelse. Prøv igen.",
		callLost: "Opkaldet blev afbrudt.",
		result: "{room}: {result}",
		resultPlayed: "Afspillet",
		resultSent: "Sendt",
		resultMuted: "Lyd fra",
		resultOffline: "Offline",
		resultInterrupted: "Afbrudt",
		resultFailed: "Ikke afspillet",
		ringing: "Det ringer…",
		resultEnded: "Opkald afsluttet",
		resultDeclined: "Afvist",
		resultNoAnswer: "Intet svar",
		resultBusy: "Optaget",
		resultUnsupported: "Appen skal opdateres",
		shownAreas: "Områder på dette kort",
		shownAreasHelp: "Lad feltet stå tomt for at vise alle områder med panel.",
		compact: "Kompakt",
		compactHelp: "Når kortet kun viser ét område, skal området og begge knapper vises på samme linje.",
		iconsOnly: "Kun ikoner",
		iconsOnlyHelp: "Vis begge knapper som ikoner ved siden af titlen for at gøre kortet lavere."
	} },
	de: { broadcast: {
		heading: "Panel Assistant Durchsage",
		description: "Halte eine Taste gedrückt und sprich über die Panels in deinem Zuhause.",
		rooms: "Räume",
		panels: "{count} Panels",
		panelsOne: "{count} Panel",
		noRooms: "Es gibt noch keine Panels für Durchsagen.",
		noneShown: "Die für diese Karte gewählten Bereiche haben keine weiteren Panels.",
		roomsFailed: "Die Räume konnten nicht geladen werden. Drücke die Taste für einen neuen Versuch.",
		pickRoom: "Wähle zuerst mindestens einen Raum aus.",
		idle: "Zum Sprechen gedrückt halten",
		starting: "Wird gestartet…",
		live: "Jetzt sprechen",
		finishing: "Wird abgeschlossen…",
		needsHttps: "Das Mikrofon funktioniert nur, wenn du Home Assistant über HTTPS öffnest.",
		panelApp: "Von diesem Panel aus kannst du noch keine Durchsagen senden.",
		panelBusy: "Lautsprecher oder Mikrofon dieses Panels ist belegt. Versuche es gleich erneut.",
		panelMuted: "Das Mikrofon dieses Panels ist stummgeschaltet.",
		microphoneFailed: "Das Mikrofon konnte nicht verwendet werden. Prüfe, ob ein Mikrofon angeschlossen ist und dieser Browser darauf zugreifen darf.",
		nothingSent: "Es wurde nichts gesendet. Halte die Taste beim Sprechen gedrückt.",
		startFailed: "Die Durchsage konnte nicht gestartet werden. Versuche es erneut.",
		connectionLost: "Die Verbindung zu Home Assistant wurde unterbrochen. Versuche es erneut, sobald die Verbindung wiederhergestellt ist.",
		limitReached: "Die Höchstdauer von {seconds} Sekunden wurde erreicht.",
		noResult: "Aus den Räumen kam keine Rückmeldung.",
		call: "Anrufen",
		calling: "Wähle…",
		connecting: "Verbindung wird hergestellt…",
		talking: "Im Gespräch",
		cancelCall: "Abbrechen",
		hangUp: "Auflegen",
		callBusy: "Dieses Panel ist bereits im Gespräch.",
		callFailed: "Die Verbindung konnte nicht hergestellt werden. Versuche es erneut.",
		callLost: "Die Verbindung wurde unterbrochen.",
		result: "{room}: {result}",
		resultPlayed: "Wiedergegeben",
		resultSent: "Gesendet",
		resultMuted: "Stummgeschaltet",
		resultOffline: "Offline",
		resultInterrupted: "Unterbrochen",
		resultFailed: "Nicht abgespielt",
		ringing: "Es klingelt…",
		resultEnded: "Anruf beendet",
		resultDeclined: "Abgelehnt",
		resultNoAnswer: "Keine Antwort",
		resultBusy: "Besetzt",
		resultUnsupported: "App-Update erforderlich",
		shownAreas: "Bereiche auf dieser Karte",
		shownAreasHelp: "Leer lassen, um alle Bereiche mit Panel anzuzeigen.",
		compact: "Kompakt",
		compactHelp: "Wenn die Karte nur einen Bereich zeigt, zeige ihn und beide Schaltflächen in derselben Zeile an.",
		iconsOnly: "Nur Symbole",
		iconsOnlyHelp: "Zeige beide Schaltflächen als Symbole neben dem Titel an, um die Höhe der Karte zu verringern."
	} },
	es: { broadcast: {
		heading: "Panel Assistant Anuncio",
		description: "Mantén pulsado un botón y habla a través de los paneles de tu casa.",
		rooms: "Habitaciones",
		panels: "{count} paneles",
		panelsOne: "{count} panel",
		noRooms: "Aún no hay paneles a los que enviar anuncios.",
		noneShown: "No hay otros paneles en las áreas elegidas para esta tarjeta.",
		roomsFailed: "No se pudieron cargar las habitaciones. Pulsa el botón para volver a intentarlo.",
		pickRoom: "Elige primero al menos una habitación.",
		idle: "Mantén pulsado para hablar",
		starting: "Iniciando…",
		live: "Habla ahora",
		finishing: "Finalizando…",
		needsHttps: "El micrófono solo funciona si abres Home Assistant mediante HTTPS.",
		panelApp: "Aún no se pueden enviar anuncios desde este panel.",
		panelBusy: "El altavoz o el micrófono de este panel está en uso. Inténtalo de nuevo en breve.",
		panelMuted: "El micrófono de este panel está silenciado.",
		microphoneFailed: "No se pudo usar el micrófono. Comprueba que haya uno conectado y que este navegador tenga permiso para usarlo.",
		nothingSent: "No se envió nada. Mantén pulsado el botón mientras hablas.",
		startFailed: "No se pudo iniciar el anuncio. Vuelve a intentarlo.",
		connectionLost: "Se perdió la conexión con Home Assistant. Vuelve a intentarlo cuando se restablezca.",
		limitReached: "Se alcanzó el límite de {seconds} segundos.",
		noResult: "Ninguna habitación devolvió un resultado.",
		call: "Llamar",
		calling: "Llamando…",
		connecting: "Conectando…",
		talking: "En una llamada",
		cancelCall: "Cancelar",
		hangUp: "Colgar",
		callBusy: "Este panel ya está en una llamada.",
		callFailed: "No se pudo establecer la llamada. Inténtalo de nuevo.",
		callLost: "Se ha cortado la llamada.",
		result: "{room}: {result}",
		resultPlayed: "Reproducido",
		resultSent: "Enviado",
		resultMuted: "Silenciado",
		resultOffline: "Sin conexión",
		resultInterrupted: "Interrumpido",
		resultFailed: "No se reprodujo",
		ringing: "Sonando…",
		resultEnded: "Llamada finalizada",
		resultDeclined: "Rechazada",
		resultNoAnswer: "Sin respuesta",
		resultBusy: "Ocupado",
		resultUnsupported: "Hay que actualizar la aplicación",
		shownAreas: "Áreas de esta tarjeta",
		shownAreasHelp: "Deja en blanco para mostrar todas las áreas con panel.",
		compact: "Compacto",
		compactHelp: "Cuando la tarjeta muestre una sola área, coloca el área y ambos botones en la misma línea.",
		iconsOnly: "Solo iconos",
		iconsOnlyHelp: "Muestra ambos botones como iconos junto al título para reducir la altura de la tarjeta."
	} },
	fi: { broadcast: {
		heading: "Panel Assistant Kuulutus",
		description: "Pidä painiketta painettuna ja kuuluta kotisi paneelien kautta.",
		rooms: "Huoneet",
		panels: "{count} paneelia",
		panelsOne: "{count} paneeli",
		noRooms: "Kuulutusta ei voi vielä lähettää yhdellekään paneelille.",
		noneShown: "Tälle kortille valituilla alueilla ei ole muita paneeleja.",
		roomsFailed: "Huoneita ei voitu ladata. Yritä uudelleen painamalla painiketta.",
		pickRoom: "Valitse ensin vähintään yksi huone.",
		idle: "Pidä pohjassa ja puhu",
		starting: "Käynnistetään…",
		live: "Puhu nyt",
		finishing: "Viimeistellään…",
		needsHttps: "Mikrofoni toimii vain, kun Home Assistant avataan HTTPS-yhteydellä.",
		panelApp: "Tästä paneelista ei vielä voi lähettää kuulutuksia.",
		panelBusy: "Tämän paneelin kaiutin tai mikrofoni on käytössä. Yritä hetken kuluttua uudelleen.",
		panelMuted: "Tämän paneelin mikrofoni on mykistetty.",
		microphoneFailed: "Mikrofonia ei voitu käyttää. Tarkista, että mikrofoni on liitetty ja että selain saa käyttää sitä.",
		nothingSent: "Mitään ei lähetetty. Pidä painiketta painettuna puhuessasi.",
		startFailed: "Kuulutuksen aloittaminen epäonnistui. Yritä uudelleen.",
		connectionLost: "Yhteys Home Assistantiin katkesi. Yritä uudelleen, kun yhteys palautuu.",
		limitReached: "{seconds} sekunnin aikaraja täyttyi.",
		noResult: "Huoneista ei saatu tuloksia.",
		call: "Soita",
		calling: "Soitetaan…",
		connecting: "Yhdistetään…",
		talking: "Puhelu käynnissä",
		cancelCall: "Peruuta",
		hangUp: "Lopeta",
		callBusy: "Tässä paneelissa on jo puhelu käynnissä.",
		callFailed: "Puhelun yhdistäminen epäonnistui. Yritä uudelleen.",
		callLost: "Puhelu katkesi.",
		result: "{room}: {result}",
		resultPlayed: "Toistettu",
		resultSent: "Lähetetty",
		resultMuted: "Mykistetty",
		resultOffline: "Ei yhteyttä",
		resultInterrupted: "Keskeytyi",
		resultFailed: "Ei toistettu",
		ringing: "Hälyttää…",
		resultEnded: "Puhelu päättyi",
		resultDeclined: "Puhelu hylättiin",
		resultNoAnswer: "Ei vastausta",
		resultBusy: "Varattu",
		resultUnsupported: "Sovellus on päivitettävä",
		shownAreas: "Kortilla näkyvät alueet",
		shownAreasHelp: "Jätä tyhjäksi näyttääksesi kaikki alueet, joilla on paneeli.",
		compact: "Tiivis",
		compactHelp: "Kun kortilla näkyy vain yksi alue, näytä se ja molemmat painikkeet samalla rivillä.",
		iconsOnly: "Vain kuvakkeet",
		iconsOnlyHelp: "Madalla korttia näyttämällä molemmat painikkeet kuvakkeina otsikon vieressä."
	} },
	fr: { broadcast: {
		heading: "Panel Assistant Annonce",
		description: "Maintenez le bouton enfoncé pour parler via les panneaux de votre domicile.",
		rooms: "Pièces",
		panels: "{count} panneaux",
		panelsOne: "{count} panneau",
		noRooms: "Aucun panneau ne peut encore recevoir d’annonce.",
		noneShown: "Les pièces choisies pour cette carte n’ont pas d’autre panneau.",
		roomsFailed: "Impossible de charger les pièces. Appuyez sur le bouton pour réessayer.",
		pickRoom: "Choisissez d’abord au moins une pièce.",
		idle: "Maintenir enfoncé pour parler",
		starting: "Démarrage…",
		live: "Parlez maintenant",
		finishing: "Finalisation…",
		needsHttps: "Le micro ne fonctionne que si vous ouvrez Home Assistant via HTTPS.",
		panelApp: "L’envoi depuis ce panneau n’est pas encore disponible.",
		panelBusy: "Le haut-parleur ou le microphone de ce panneau est utilisé. Réessayez dans un instant.",
		panelMuted: "Le microphone de ce panneau est coupé.",
		microphoneFailed: "Impossible d’utiliser le micro. Vérifiez qu’un micro est connecté et que ce navigateur est autorisé à l’utiliser.",
		nothingSent: "Rien n’a été envoyé. Maintenez le bouton enfoncé pendant que vous parlez.",
		startFailed: "Impossible de lancer l’annonce. Réessayez.",
		connectionLost: "Connexion à Home Assistant perdue. Réessayez une fois la connexion rétablie.",
		limitReached: "La limite de {seconds} secondes a été atteinte.",
		noResult: "Aucune pièce n’a renvoyé de résultat.",
		call: "Appeler",
		calling: "Appel en cours…",
		connecting: "Connexion…",
		talking: "En communication",
		cancelCall: "Annuler",
		hangUp: "Raccrocher",
		callBusy: "Ce panneau est déjà en communication.",
		callFailed: "Impossible d’établir la communication. Réessayez.",
		callLost: "La communication a été coupée.",
		result: "{room} : {result}",
		resultPlayed: "Lecture effectuée",
		resultSent: "Envoyée",
		resultMuted: "Son coupé",
		resultOffline: "Hors ligne",
		resultInterrupted: "Interrompue",
		resultFailed: "Lecture impossible",
		ringing: "Ça sonne…",
		resultEnded: "Appel terminé",
		resultDeclined: "Appel refusé",
		resultNoAnswer: "Sans réponse",
		resultBusy: "Occupé",
		resultUnsupported: "Mise à jour de l’application requise",
		shownAreas: "Pièces affichées sur cette carte",
		shownAreasHelp: "Laissez vide pour afficher toutes les pièces avec un panneau.",
		compact: "Compact",
		compactHelp: "Si la carte n’affiche qu’une seule pièce, affichez-la sur la même ligne que les deux boutons.",
		iconsOnly: "Icônes uniquement",
		iconsOnlyHelp: "Affichez les deux boutons sous forme d’icônes à côté du titre pour réduire la hauteur de la carte."
	} },
	hu: { broadcast: {
		heading: "Panel Assistant Bemondás",
		description: "Tartsa nyomva a gombot, és beszéljen az otthonában lévő paneleken keresztül.",
		rooms: "Helyiségek",
		panels: "{count} panel",
		panelsOne: "{count} panel",
		noRooms: "Még nincs olyan panel, amelyre bemondást küldhetne.",
		noneShown: "A kártyához választott területeken nincs másik panel.",
		roomsFailed: "Nem sikerült betölteni a helyiségeket. Az újrapróbálkozáshoz nyomja meg a gombot.",
		pickRoom: "Először válasszon ki legalább egy helyiséget.",
		idle: "Beszédhez tartsa nyomva",
		starting: "Indítás…",
		live: "Most beszéljen",
		finishing: "Befejezés…",
		needsHttps: "A mikrofon csak akkor működik, ha HTTPS-en keresztül nyitja meg a Home Assistant felületét.",
		panelApp: "Erről a panelről még nem lehet bemondást küldeni.",
		panelBusy: "A panel hangszórója vagy mikrofonja foglalt. Próbáld újra hamarosan.",
		panelMuted: "A panel mikrofonja el van némítva.",
		microphoneFailed: "Nem sikerült használni a mikrofont. Ellenőrizze, hogy csatlakoztatva van-e, és hogy a böngésző használhatja-e.",
		nothingSent: "Nem történt küldés. Beszéd közben tartsa nyomva a gombot.",
		startFailed: "Nem sikerült elindítani a bemondást. Próbálja újra.",
		connectionLost: "Megszakadt a kapcsolat a Home Assistant rendszerrel. Ha helyreáll, próbálja újra.",
		limitReached: "Lejárt az időkeret ({seconds} másodperc).",
		noResult: "Egyik helyiségből sem érkezett visszajelzés.",
		call: "Hívás",
		calling: "Hívás…",
		connecting: "Kapcsolódás…",
		talking: "Hívásban",
		cancelCall: "Mégse",
		hangUp: "Bontás",
		callBusy: "Ezen a panelen már folyamatban van egy hívás.",
		callFailed: "Nem sikerült létrehozni a hívást. Próbáld újra.",
		callLost: "A hívás megszakadt.",
		result: "{room}: {result}",
		resultPlayed: "Lejátszva",
		resultSent: "Elküldve",
		resultMuted: "Némítva",
		resultOffline: "Offline",
		resultInterrupted: "Megszakítva",
		resultFailed: "Nem sikerült lejátszani",
		ringing: "Kicseng…",
		resultEnded: "Hívás vége",
		resultDeclined: "Elutasítva",
		resultNoAnswer: "Nincs válasz",
		resultBusy: "Foglalt",
		resultUnsupported: "Frissíteni kell az alkalmazást",
		shownAreas: "A kártyán megjelenő területek",
		shownAreasHelp: "Hagyd üresen, ha minden olyan területet meg szeretnél jeleníteni, ahol van panel.",
		compact: "Kompakt",
		compactHelp: "Ha a kártyán csak egy terület jelenik meg, a terület és mindkét gomb egy sorban legyen.",
		iconsOnly: "Csak ikonok",
		iconsOnlyHelp: "Mindkét gomb ikonként jelenjen meg a cím mellett, hogy a kártya alacsonyabb legyen."
	} },
	it: { broadcast: {
		heading: "Panel Assistant Annuncio",
		description: "Tieni premuto un pulsante e parla attraverso i pannelli di casa.",
		rooms: "Stanze",
		panels: "{count} pannelli",
		panelsOne: "{count} pannello",
		noRooms: "Non ci sono ancora pannelli a cui inviare annunci.",
		noneShown: "Nelle aree scelte per questa scheda non ci sono altri pannelli.",
		roomsFailed: "Impossibile caricare le stanze. Premi il pulsante per riprovare.",
		pickRoom: "Scegli prima almeno una stanza.",
		idle: "Tieni premuto per parlare",
		starting: "Avvio…",
		live: "Parla ora",
		finishing: "Conclusione in corso…",
		needsHttps: "Il microfono funziona solo se apri Home Assistant tramite HTTPS.",
		panelApp: "Non è ancora possibile inviare annunci da questo pannello.",
		panelBusy: "L'altoparlante o il microfono di questo pannello è in uso. Riprova tra poco.",
		panelMuted: "Il microfono di questo pannello è disattivato.",
		microphoneFailed: "Impossibile usare il microfono. Verifica che ne sia collegato uno e che il browser sia autorizzato a usarlo.",
		nothingSent: "Non è stato inviato nulla. Tieni premuto il pulsante mentre parli.",
		startFailed: "Impossibile avviare l’annuncio. Riprova.",
		connectionLost: "Connessione a Home Assistant persa. Riprova quando viene ripristinata.",
		limitReached: "È stato raggiunto il limite di {seconds} secondi.",
		noResult: "Nessuna stanza ha restituito un risultato.",
		call: "Chiama",
		calling: "Chiamata in corso…",
		connecting: "Connessione in corso…",
		talking: "In conversazione",
		cancelCall: "Annulla",
		hangUp: "Riaggancia",
		callBusy: "Questo pannello è già impegnato in una chiamata.",
		callFailed: "Impossibile stabilire la chiamata. Riprova.",
		callLost: "La chiamata si è interrotta.",
		result: "{room}: {result}",
		resultPlayed: "Riprodotto",
		resultSent: "Inviato",
		resultMuted: "Silenziato",
		resultOffline: "Offline",
		resultInterrupted: "Interrotto",
		resultFailed: "Non riprodotto",
		ringing: "Squilla…",
		resultEnded: "Chiamata terminata",
		resultDeclined: "Rifiutata",
		resultNoAnswer: "Nessuna risposta",
		resultBusy: "Occupato",
		resultUnsupported: "Aggiornamento dell’app necessario",
		shownAreas: "Aree in questa scheda",
		shownAreasHelp: "Lascia vuoto per mostrare tutte le aree con un pannello.",
		compact: "Compatta",
		compactHelp: "Quando la scheda mostra una sola area, disponi l’area e i due pulsanti sulla stessa riga.",
		iconsOnly: "Solo icone",
		iconsOnlyHelp: "Mostra entrambi i pulsanti come icone accanto al titolo per ridurre l’altezza della scheda."
	} },
	nb: { broadcast: {
		heading: "Panel Assistant Fellesmelding",
		description: "Hold inne en knapp og snakk til panelene i hjemmet ditt.",
		rooms: "Rom",
		panels: "{count} paneler",
		panelsOne: "{count} panel",
		noRooms: "Det er ingen paneler å sende fellesmeldinger til ennå.",
		noneShown: "Ingen andre paneler i områdene som er valgt for dette kortet.",
		roomsFailed: "Kunne ikke laste inn rommene. Trykk på knappen for å prøve igjen.",
		pickRoom: "Velg minst ett rom først.",
		idle: "Hold inne for å snakke",
		starting: "Starter …",
		live: "Snakk nå",
		finishing: "Avslutter …",
		needsHttps: "Mikrofonen virker bare når Home Assistant åpnes via HTTPS.",
		panelApp: "Det er ennå ikke mulig å sende fra dette panelet.",
		panelBusy: "Panelets høyttaler eller mikrofon er i bruk. Prøv igjen om litt.",
		panelMuted: "Panelets mikrofon er dempet.",
		microphoneFailed: "Kunne ikke bruke mikrofonen. Sjekk at en mikrofon er koblet til, og at nettleseren har tillatelse til å bruke den.",
		nothingSent: "Ingenting ble sendt. Hold knappen inne mens du snakker.",
		startFailed: "Kunne ikke starte sendingen. Prøv igjen.",
		connectionLost: "Mistet forbindelsen til Home Assistant. Prøv igjen når forbindelsen er tilbake.",
		limitReached: "Tidsgrensen på {seconds} sekunder er nådd.",
		noResult: "Ingen resultater kom tilbake fra rommene.",
		call: "Ring",
		calling: "Ringer opp…",
		connecting: "Kobler til…",
		talking: "I samtale",
		cancelCall: "Avbryt",
		hangUp: "Legg på",
		callBusy: "Dette panelet er allerede i en samtale.",
		callFailed: "Kunne ikke koble opp samtalen. Prøv igjen.",
		callLost: "Samtalen ble brutt.",
		result: "{room}: {result}",
		resultPlayed: "Spilt av",
		resultSent: "Sendt",
		resultMuted: "Dempet",
		resultOffline: "Frakoblet",
		resultInterrupted: "Avbrutt",
		resultFailed: "Ikke avspilt",
		ringing: "Det ringer…",
		resultEnded: "Samtalen er avsluttet",
		resultDeclined: "Avvist",
		resultNoAnswer: "Ingen svarte",
		resultBusy: "Opptatt",
		resultUnsupported: "Appen må oppdateres",
		shownAreas: "Områder på dette kortet",
		shownAreasHelp: "La stå tomt for å vise alle områder med panel.",
		compact: "Kompakt",
		compactHelp: "Når kortet bare viser ett område, vises området og begge knappene på samme linje.",
		iconsOnly: "Bare ikoner",
		iconsOnlyHelp: "Vis begge knappene som ikoner ved siden av tittelen for å gjøre kortet lavere."
	} },
	nl: { broadcast: {
		heading: "Panel Assistant Omroepbericht",
		description: "Houd een knop ingedrukt en spreek via de panelen in je huis.",
		rooms: "Kamers",
		panels: "{count} panelen",
		panelsOne: "{count} paneel",
		noRooms: "Er zijn nog geen panelen om een omroepbericht naar te sturen.",
		noneShown: "De voor deze kaart gekozen ruimtes hebben geen andere panelen.",
		roomsFailed: "De kamers konden niet worden geladen. Druk op de knop om het opnieuw te proberen.",
		pickRoom: "Kies eerst minstens één kamer.",
		idle: "Ingedrukt houden om te praten",
		starting: "Starten…",
		live: "Spreek nu",
		finishing: "Afronden…",
		needsHttps: "De microfoon werkt alleen als je Home Assistant via HTTPS opent.",
		panelApp: "Je kunt vanaf dit paneel nog geen omroepberichten versturen.",
		panelBusy: "De luidspreker of microfoon van dit paneel is in gebruik. Probeer het zo nog eens.",
		panelMuted: "De microfoon van dit paneel is gedempt.",
		microphoneFailed: "De microfoon kon niet worden gebruikt. Controleer of er een microfoon is aangesloten en of deze browser die mag gebruiken.",
		nothingSent: "Er is niets verzonden. Houd de knop ingedrukt terwijl je spreekt.",
		startFailed: "Het omroepbericht kon niet worden gestart. Probeer het opnieuw.",
		connectionLost: "De verbinding met Home Assistant is verbroken. Probeer het opnieuw zodra de verbinding is hersteld.",
		limitReached: "De limiet van {seconds} seconden is bereikt.",
		noResult: "Er kwam geen reactie uit de kamers.",
		call: "Bel",
		calling: "Bellen…",
		connecting: "Verbinding maken…",
		talking: "In gesprek",
		cancelCall: "Annuleer",
		hangUp: "Ophangen",
		callBusy: "Dit paneel is al in gesprek.",
		callFailed: "De verbinding kwam niet tot stand. Probeer het opnieuw.",
		callLost: "De verbinding is verbroken.",
		result: "{room}: {result}",
		resultPlayed: "Afgespeeld",
		resultSent: "Verzonden",
		resultMuted: "Gedempt",
		resultOffline: "Offline",
		resultInterrupted: "Onderbroken",
		resultFailed: "Niet afgespeeld",
		ringing: "Gaat over…",
		resultEnded: "Gesprek beëindigd",
		resultDeclined: "Geweigerd",
		resultNoAnswer: "Geen gehoor",
		resultBusy: "Bezet",
		resultUnsupported: "App-update nodig",
		shownAreas: "Ruimtes op deze kaart",
		shownAreasHelp: "Laat leeg om alle ruimtes met een paneel te tonen.",
		compact: "Compact",
		compactHelp: "Als de kaart maar één ruimte toont, zet die ruimte en beide knoppen dan op één regel.",
		iconsOnly: "Alleen pictogrammen",
		iconsOnlyHelp: "Toon beide knoppen als pictogrammen naast de titel om de kaart minder hoog te maken."
	} },
	pl: { broadcast: {
		heading: "Panel Assistant Komunikat głosowy",
		description: "Przytrzymaj przycisk i mów do paneli w domu.",
		rooms: "Pomieszczenia",
		panels: "Panele: {count}",
		"panels.few": "{count} panele",
		"panels.many": "{count} paneli",
		panelsOne: "{count} panel",
		noRooms: "Nie ma jeszcze paneli, do których można wysłać komunikat.",
		noneShown: "W obszarach wybranych dla tej karty nie ma innych paneli.",
		roomsFailed: "Nie udało się wczytać pomieszczeń. Naciśnij przycisk, aby spróbować ponownie.",
		pickRoom: "Najpierw wybierz co najmniej jedno pomieszczenie.",
		idle: "Przytrzymaj, aby mówić",
		starting: "Uruchamianie…",
		live: "Mów teraz",
		finishing: "Kończenie…",
		needsHttps: "Mikrofon działa tylko wtedy, gdy Home Assistant jest otwarty przez HTTPS.",
		panelApp: "Wysyłanie komunikatów z tego panelu nie jest jeszcze dostępne.",
		panelBusy: "Głośnik lub mikrofon tego panelu jest zajęty. Spróbuj znów za chwilę.",
		panelMuted: "Mikrofon tego panelu jest wyciszony.",
		microphoneFailed: "Nie udało się użyć mikrofonu. Sprawdź, czy mikrofon jest podłączony i czy ta przeglądarka ma do niego dostęp.",
		nothingSent: "Nic nie wysłano. Przytrzymuj przycisk przez cały czas mówienia.",
		startFailed: "Nie udało się rozpocząć nadawania. Spróbuj ponownie.",
		connectionLost: "Utracono połączenie z Home Assistant. Spróbuj ponownie po przywróceniu połączenia.",
		limitReached: "Osiągnięto limit czasu ({seconds} s).",
		noResult: "Nie otrzymano wyników z pomieszczeń.",
		call: "Zadzwoń",
		calling: "Wybieranie…",
		connecting: "Łączenie…",
		talking: "Trwa rozmowa",
		cancelCall: "Anuluj",
		hangUp: "Rozłącz się",
		callBusy: "Na tym panelu trwa już rozmowa.",
		callFailed: "Nie udało się nawiązać połączenia. Spróbuj ponownie.",
		callLost: "Połączenie zostało przerwane.",
		result: "{room}: {result}",
		resultPlayed: "Odtworzono",
		resultSent: "Wysłano",
		resultMuted: "Wyciszono",
		resultOffline: "Offline",
		resultInterrupted: "Przerwano",
		resultFailed: "Nie odtworzono",
		ringing: "Dzwonienie…",
		resultEnded: "Połączenie zakończone",
		resultDeclined: "Połączenie odrzucone",
		resultNoAnswer: "Brak odpowiedzi",
		resultBusy: "Zajęte",
		resultUnsupported: "Wymagana aktualizacja aplikacji",
		shownAreas: "Obszary na tej karcie",
		shownAreasHelp: "Zostaw puste, aby pokazać wszystkie obszary z panelem.",
		compact: "Tryb kompaktowy",
		compactHelp: "Gdy karta pokazuje tylko jeden obszar, umieść go i oba przyciski w jednym wierszu.",
		iconsOnly: "Tylko ikony",
		iconsOnlyHelp: "Wyświetl oba przyciski jako ikony obok tytułu, aby zmniejszyć wysokość karty."
	} },
	pt: { broadcast: {
		heading: "Panel Assistant Transmissão",
		description: "Mantenha um botão premido e fale para os painéis da sua casa.",
		rooms: "Divisões",
		panels: "{count} painéis",
		panelsOne: "{count} painel",
		noRooms: "Ainda não há painéis para os quais transmitir.",
		noneShown: "As áreas escolhidas para este cartão não têm outros painéis.",
		roomsFailed: "Não foi possível carregar as divisões. Prima o botão para tentar novamente.",
		pickRoom: "Escolha primeiro pelo menos uma divisão.",
		idle: "Mantenha premido para falar",
		starting: "A iniciar…",
		live: "Fale agora",
		finishing: "A terminar…",
		needsHttps: "O microfone só funciona se abrir o Home Assistant por HTTPS.",
		panelApp: "Ainda não é possível transmitir a partir deste painel.",
		panelBusy: "O altifalante ou o microfone deste painel está em uso. Tente de novo daqui a pouco.",
		panelMuted: "O microfone deste painel está silenciado.",
		microphoneFailed: "Não foi possível usar o microfone. Verifique se há um microfone ligado e se este navegador tem permissão para o usar.",
		nothingSent: "Nada foi enviado. Mantenha o botão premido enquanto fala.",
		startFailed: "Não foi possível iniciar a transmissão. Tente novamente.",
		connectionLost: "A ligação ao Home Assistant foi interrompida. Tente novamente quando a ligação for restabelecida.",
		limitReached: "Foi atingido o limite de {seconds} segundos.",
		noResult: "Nenhuma divisão devolveu um resultado.",
		call: "Ligar",
		calling: "A chamar…",
		connecting: "A estabelecer ligação…",
		talking: "Em chamada",
		cancelCall: "Cancelar",
		hangUp: "Desligar",
		callBusy: "Este painel já está em chamada.",
		callFailed: "Não foi possível estabelecer a chamada. Tente novamente.",
		callLost: "A chamada foi interrompida.",
		result: "{room}: {result}",
		resultPlayed: "Reproduzido",
		resultSent: "Enviada",
		resultMuted: "Silenciado",
		resultOffline: "Offline",
		resultInterrupted: "Interrompida",
		resultFailed: "Não reproduzida",
		ringing: "A tocar…",
		resultEnded: "Chamada terminada",
		resultDeclined: "Recusada",
		resultNoAnswer: "Sem resposta",
		resultBusy: "Ocupado",
		resultUnsupported: "É necessário atualizar a aplicação",
		shownAreas: "Áreas neste cartão",
		shownAreasHelp: "Deixe em branco para mostrar todas as áreas com painel.",
		compact: "Compacto",
		compactHelp: "Quando o cartão mostrar apenas uma área, coloque a área e os dois botões na mesma linha.",
		iconsOnly: "Apenas ícones",
		iconsOnlyHelp: "Mostre os dois botões como ícones junto ao título para reduzir a altura do cartão."
	} },
	"pt-BR": { broadcast: {
		heading: "Panel Assistant Transmissão",
		description: "Pressione e segure um botão para falar com os painéis da sua casa.",
		rooms: "Cômodos",
		panels: "{count} painéis",
		panelsOne: "{count} painel",
		noRooms: "Ainda não há painéis para receber a transmissão.",
		noneShown: "Não há outros painéis nas áreas escolhidas para este cartão.",
		roomsFailed: "Não foi possível carregar os cômodos. Pressione o botão para tentar novamente.",
		pickRoom: "Escolha pelo menos um cômodo primeiro.",
		idle: "Segure para falar",
		starting: "Iniciando…",
		live: "Fale agora",
		finishing: "Finalizando…",
		needsHttps: "O microfone só funciona se você abrir o Home Assistant via HTTPS.",
		panelApp: "Ainda não é possível transmitir deste painel.",
		panelBusy: "O alto-falante ou o microfone deste painel está em uso. Tente de novo em instantes.",
		panelMuted: "O microfone deste painel está silenciado.",
		microphoneFailed: "Não foi possível usar o microfone. Confira se há um microfone conectado e se este navegador tem permissão para usá-lo.",
		nothingSent: "Nada foi enviado. Mantenha o botão pressionado enquanto fala.",
		startFailed: "Não foi possível iniciar a transmissão. Tente novamente.",
		connectionLost: "A conexão com o Home Assistant foi perdida. Tente novamente quando a conexão voltar.",
		limitReached: "Foi atingido o limite de {seconds} segundos.",
		noResult: "Nenhum cômodo retornou um resultado.",
		call: "Ligar",
		calling: "Ligando…",
		connecting: "Conectando…",
		talking: "Em chamada",
		cancelCall: "Cancelar",
		hangUp: "Desligar",
		callBusy: "Este painel já está em uma chamada.",
		callFailed: "Não foi possível conectar a chamada. Tente novamente.",
		callLost: "A chamada caiu.",
		result: "{room}: {result}",
		resultPlayed: "Reproduzido",
		resultSent: "Enviada",
		resultMuted: "Silenciado",
		resultOffline: "Offline",
		resultInterrupted: "Interrompida",
		resultFailed: "Não reproduzida",
		ringing: "Chamando…",
		resultEnded: "Chamada encerrada",
		resultDeclined: "Recusada",
		resultNoAnswer: "Sem resposta",
		resultBusy: "Ocupado",
		resultUnsupported: "É preciso atualizar o app",
		shownAreas: "Áreas neste cartão",
		shownAreasHelp: "Deixe em branco para mostrar todas as áreas com painel.",
		compact: "Compacto",
		compactHelp: "Quando o cartão mostrar apenas uma área, exiba a área e os dois botões na mesma linha.",
		iconsOnly: "Apenas ícones",
		iconsOnlyHelp: "Exiba os dois botões como ícones ao lado do título para reduzir a altura do cartão."
	} },
	ro: { broadcast: {
		heading: "Panel Assistant Anunț",
		description: "Ține apăsat butonul și vorbește prin panourile din locuință.",
		rooms: "Camere",
		panels: "Panouri: {count}",
		"panels.few": "{count} panouri",
		panelsOne: "Panouri: {count}",
		noRooms: "Încă nu există panouri către care să trimiți anunțuri.",
		noneShown: "Zonele alese pentru acest card nu au alte panouri.",
		roomsFailed: "Camerele nu au putut fi încărcate. Apasă butonul pentru a încerca din nou.",
		pickRoom: "Alege mai întâi cel puțin o cameră.",
		idle: "Ține apăsat și vorbește",
		starting: "Se pornește…",
		live: "Vorbește acum",
		finishing: "Se finalizează…",
		needsHttps: "Microfonul funcționează doar dacă deschizi Home Assistant prin HTTPS.",
		panelApp: "Trimiterea de pe acest panou nu este încă disponibilă.",
		panelBusy: "Difuzorul sau microfonul acestui panou este în uz. Încearcă din nou peste câteva clipe.",
		panelMuted: "Microfonul acestui panou este dezactivat.",
		microphoneFailed: "Microfonul nu a putut fi folosit. Verifică dacă este conectat un microfon și dacă browserul are permisiunea de a-l folosi.",
		nothingSent: "Nu s-a trimis nimic. Ține butonul apăsat cât timp vorbești.",
		startFailed: "Anunțul nu a putut porni. Încearcă din nou.",
		connectionLost: "S-a pierdut conexiunea cu Home Assistant. Încearcă din nou când se restabilește.",
		limitReached: "S-a atins limita de timp ({seconds} s).",
		noResult: "Nu s-a primit niciun rezultat din camere.",
		call: "Sună",
		calling: "Se apelează…",
		connecting: "Se conectează…",
		talking: "În apel",
		cancelCall: "Anulează",
		hangUp: "Închide",
		callBusy: "Acest panou este deja într-un apel.",
		callFailed: "Apelul nu a putut fi conectat. Încearcă din nou.",
		callLost: "Apelul s-a întrerupt.",
		result: "{room}: {result}",
		resultPlayed: "Redat",
		resultSent: "Trimis",
		resultMuted: "Sunet dezactivat",
		resultOffline: "Offline",
		resultInterrupted: "Întrerupt",
		resultFailed: "Nu s-a redat",
		ringing: "Sună…",
		resultEnded: "Apel încheiat",
		resultDeclined: "Apel refuzat",
		resultNoAnswer: "Fără răspuns",
		resultBusy: "Ocupat",
		resultUnsupported: "Aplicația trebuie actualizată",
		shownAreas: "Zone afișate pe acest card",
		shownAreasHelp: "Lasă câmpul gol pentru a afișa toate zonele cu panouri.",
		compact: "Compact",
		compactHelp: "Când cardul afișează o singură zonă, afișează zona și ambele butoane pe același rând.",
		iconsOnly: "Doar pictograme",
		iconsOnlyHelp: "Afișează ambele butoane ca pictograme lângă titlu pentru a reduce înălțimea cardului."
	} },
	sv: { broadcast: {
		heading: "Panel Assistant Utrop",
		description: "Håll en knapp intryckt och tala till panelerna i ditt hem.",
		rooms: "Rum",
		panels: "{count} paneler",
		panelsOne: "{count} panel",
		noRooms: "Det finns inga paneler att göra utrop till ännu.",
		noneShown: "Inga andra paneler i områdena som valts för det här kortet.",
		roomsFailed: "Det gick inte att läsa in rummen. Tryck på knappen för att försöka igen.",
		pickRoom: "Välj först minst ett rum.",
		idle: "Håll in för att tala",
		starting: "Startar…",
		live: "Tala nu",
		finishing: "Avslutar…",
		needsHttps: "Mikrofonen fungerar bara när Home Assistant öppnas via HTTPS.",
		panelApp: "Det går ännu inte att göra utrop från den här panelen.",
		panelBusy: "Panelens högtalare eller mikrofon används. Försök igen om en stund.",
		panelMuted: "Panelens mikrofon är avstängd.",
		microphoneFailed: "Det gick inte att använda mikrofonen. Kontrollera att en mikrofon är ansluten och att webbläsaren får använda den.",
		nothingSent: "Inget skickades. Håll knappen intryckt medan du talar.",
		startFailed: "Det gick inte att starta utropet. Försök igen.",
		connectionLost: "Anslutningen till Home Assistant bröts. Försök igen när den är tillbaka.",
		limitReached: "Tidsgränsen på {seconds} sekunder nåddes.",
		noResult: "Inga resultat kom tillbaka från rummen.",
		call: "Ring",
		calling: "Ringer upp…",
		connecting: "Ansluter…",
		talking: "I samtal",
		cancelCall: "Avbryt",
		hangUp: "Lägg på",
		callBusy: "Den här panelen är redan i ett samtal.",
		callFailed: "Det gick inte att koppla fram samtalet. Försök igen.",
		callLost: "Samtalet bröts.",
		result: "{room}: {result}",
		resultPlayed: "Uppspelat",
		resultSent: "Skickat",
		resultMuted: "Ljud av",
		resultOffline: "Utan anslutning",
		resultInterrupted: "Avbrutet",
		resultFailed: "Spelades inte upp",
		ringing: "Ringer…",
		resultEnded: "Samtalet avslutades",
		resultDeclined: "Avvisat",
		resultNoAnswer: "Inget svar",
		resultBusy: "Upptaget",
		resultUnsupported: "Appen behöver uppdateras",
		shownAreas: "Områden på det här kortet",
		shownAreasHelp: "Lämna tomt för att visa alla områden med en panel.",
		compact: "Kompakt",
		compactHelp: "När kortet bara visar ett område visas området och båda knapparna på samma rad.",
		iconsOnly: "Endast ikoner",
		iconsOnlyHelp: "Visa båda knapparna som ikoner bredvid rubriken för att göra kortet lägre."
	} },
	uk: { broadcast: {
		heading: "Panel Assistant Голосове оголошення",
		description: "Утримуйте кнопку й говоріть до панелей у вашому домі.",
		rooms: "Кімнати",
		panels: "Панелі: {count}",
		"panels.few": "{count} панелі",
		"panels.many": "{count} панелей",
		panelsOne: "{count} панель",
		noRooms: "Ще немає панелей, на які можна надіслати оголошення.",
		noneShown: "У вибраних для цієї картки зонах немає інших панелей.",
		roomsFailed: "Не вдалося завантажити кімнати. Натисніть кнопку, щоб спробувати ще раз.",
		pickRoom: "Спочатку виберіть хоча б одну кімнату.",
		idle: "Утримуйте, щоб говорити",
		starting: "Запуск…",
		live: "Говоріть зараз",
		finishing: "Завершення…",
		needsHttps: "Мікрофон працює, лише коли Home Assistant відкрито через HTTPS.",
		panelApp: "Надсилати оголошення з цієї панелі поки що неможливо.",
		panelBusy: "Динамік або мікрофон цієї панелі зайнятий. Спробуйте ще раз за мить.",
		panelMuted: "Мікрофон цієї панелі вимкнено.",
		microphoneFailed: "Не вдалося скористатися мікрофоном. Перевірте, чи під’єднано мікрофон і чи має цей браузер дозвіл на його використання.",
		nothingSent: "Нічого не надіслано. Утримуйте кнопку, поки говорите.",
		startFailed: "Не вдалося почати трансляцію. Спробуйте ще раз.",
		connectionLost: "Зв’язок із Home Assistant втрачено. Повторіть спробу, коли зв’язок відновиться.",
		limitReached: "Досягнуто обмеження часу ({seconds} с).",
		noResult: "З кімнат не надійшло жодного результату.",
		call: "Зателефонувати",
		calling: "Виклик…",
		connecting: "З’єднання…",
		talking: "Триває розмова",
		cancelCall: "Скасувати",
		hangUp: "Завершити",
		callBusy: "На цій панелі вже триває розмова.",
		callFailed: "Не вдалося встановити з’єднання. Спробуйте ще раз.",
		callLost: "Зв’язок перервано.",
		result: "{room}: {result}",
		resultPlayed: "Відтворено",
		resultSent: "Надіслано",
		resultMuted: "Звук вимкнено",
		resultOffline: "Поза мережею",
		resultInterrupted: "Перервано",
		resultFailed: "Не відтворено",
		ringing: "Ідуть гудки…",
		resultEnded: "Виклик завершено",
		resultDeclined: "Відхилено",
		resultNoAnswer: "Немає відповіді",
		resultBusy: "Зайнято",
		resultUnsupported: "Потрібно оновити застосунок",
		shownAreas: "Зони на цій картці",
		shownAreasHelp: "Залиште поле порожнім, щоб показати всі зони з панелями.",
		compact: "Компактний вигляд",
		compactHelp: "Якщо на картці лише одна зона, розмістити її та обидві кнопки в одному рядку.",
		iconsOnly: "Лише значки",
		iconsOnlyHelp: "Показувати обидві кнопки як піктограми поруч із заголовком, щоб зменшити висоту картки."
	} },
	"zh-Hans": { broadcast: {
		heading: "Panel Assistant 广播",
		description: "按住按钮说话，向家中的面板广播。",
		rooms: "房间",
		panels: "{count} 个面板",
		panelsOne: "{count} 个面板",
		noRooms: "目前没有可接收广播的面板。",
		noneShown: "此卡片所选区域内没有其他面板。",
		roomsFailed: "无法加载房间列表。请按按钮重试。",
		pickRoom: "请先选择至少一个房间。",
		idle: "按住说话",
		starting: "正在启动…",
		live: "请说话",
		finishing: "正在结束…",
		needsHttps: "只有通过 HTTPS 打开 Home Assistant 才能使用麦克风。",
		panelApp: "暂时无法从此面板发送广播。",
		panelBusy: "此面板的扬声器或麦克风正被占用。请稍后重试。",
		panelMuted: "此面板的麦克风已静音。",
		microphoneFailed: "无法使用麦克风。请检查是否已连接麦克风，并确认此浏览器有权使用它。",
		nothingSent: "未发送任何内容。说话时请一直按住按钮。",
		startFailed: "无法开始广播。请重试。",
		connectionLost: "与 Home Assistant 的连接已断开。请在连接恢复后重试。",
		limitReached: "已达到 {seconds} 秒的时限。",
		noResult: "未收到任何房间的播放结果。",
		call: "呼叫",
		calling: "正在呼叫…",
		connecting: "正在连接…",
		talking: "通话中",
		cancelCall: "取消",
		hangUp: "挂断",
		callBusy: "此面板正在通话中。",
		callFailed: "无法接通，请重试。",
		callLost: "通话已中断。",
		result: "{room}：{result}",
		resultPlayed: "已播放",
		resultSent: "已发送",
		resultMuted: "已静音",
		resultOffline: "离线",
		resultInterrupted: "已中断",
		resultFailed: "未播放",
		ringing: "正在响铃…",
		resultEnded: "通话已结束",
		resultDeclined: "已拒接",
		resultNoAnswer: "无人接听",
		resultBusy: "占线",
		resultUnsupported: "需更新应用",
		shownAreas: "此卡片显示的区域",
		shownAreasHelp: "留空显示所有带面板的区域。",
		compact: "紧凑模式",
		compactHelp: "当此卡片仅显示一个区域时，将该区域和两个按钮显示在同一行。",
		iconsOnly: "仅显示图标",
		iconsOnlyHelp: "将两个按钮以图标形式显示在标题旁，缩减卡片高度。"
	} },
	"zh-Hant": { broadcast: {
		heading: "Panel Assistant 廣播",
		description: "按住按鈕說話，向家中的面板廣播。",
		rooms: "房間",
		panels: "{count} 部面板",
		panelsOne: "{count} 部面板",
		noRooms: "目前沒有可接收廣播的面板。",
		noneShown: "此卡片所選的區域沒有其他面板。",
		roomsFailed: "無法載入房間清單。請按下按鈕重試。",
		pickRoom: "請先選取至少一個房間。",
		idle: "按住說話",
		starting: "正在啟動…",
		live: "請說話",
		finishing: "正在結束…",
		needsHttps: "只有透過 HTTPS 開啟 Home Assistant 才能使用麥克風。",
		panelApp: "目前無法從此面板傳送廣播。",
		panelBusy: "此面板的喇叭或麥克風使用中。請稍後再試。",
		panelMuted: "此面板的麥克風已靜音。",
		microphoneFailed: "無法使用麥克風。請檢查是否已連接麥克風，並確認此瀏覽器有權使用它。",
		nothingSent: "未傳送任何內容。說話時請持續按住按鈕。",
		startFailed: "無法開始廣播。請重試。",
		connectionLost: "與 Home Assistant 的連線已中斷。請在連線恢復後重試。",
		limitReached: "已達 {seconds} 秒的時間限制。",
		noResult: "未收到任何房間的播放結果。",
		call: "撥打",
		calling: "撥號中…",
		connecting: "連線中…",
		talking: "通話中",
		cancelCall: "取消",
		hangUp: "掛斷",
		callBusy: "此面板已在通話中。",
		callFailed: "通話無法接通。請再試一次。",
		callLost: "通話中斷。",
		result: "{room}：{result}",
		resultPlayed: "已播放",
		resultSent: "已傳送",
		resultMuted: "已靜音",
		resultOffline: "離線",
		resultInterrupted: "已中斷",
		resultFailed: "未播放",
		ringing: "響鈴中…",
		resultEnded: "通話已結束",
		resultDeclined: "已拒接",
		resultNoAnswer: "無人接聽",
		resultBusy: "忙線中",
		resultUnsupported: "需要更新應用程式",
		shownAreas: "這張卡片顯示的區域",
		shownAreasHelp: "留空以顯示所有設有面板的區域。",
		compact: "精簡模式",
		compactHelp: "當這張卡片只顯示一個區域時，將該區域和兩個按鈕排在同一行。",
		iconsOnly: "僅顯示圖示",
		iconsOnlyHelp: "將兩個按鈕以圖示顯示在標題旁，縮減卡片高度。"
	} }
}), t = e.en, n = Object.keys(e);
function r(e) {
	if (typeof e != "string") return "en";
	let t = e.trim().replaceAll("_", "-").toLowerCase(), r = t.split("-")[0];
	return r === "pt" ? /^pt-br(?:-|$)/.test(t) ? "pt-BR" : t === "pt" || /^pt-pt(?:-|$)/.test(t) ? "pt" : "en" : r === "zh" ? /^zh-hans(?:-|$)/.test(t) ? "zh-Hans" : /^zh-(?:hant|tw|hk|mo)(?:-|$)/.test(t) ? "zh-Hant" : t === "zh" || /^zh-(?:cn|sg)(?:-|$)/.test(t) ? "zh-Hans" : "en" : t === "no" || /^no-no(?:-|$)/.test(t) ? "nb" : n.includes(r) ? r : "en";
}
var i = /* @__PURE__ */ new WeakMap(), a = /* @__PURE__ */ new Map();
function o(e, t) {
	return typeof Intl.PluralRules == "function" ? (a.has(e) || a.set(e, new Intl.PluralRules(e === "pt" ? "pt-PT" : e)), a.get(e).select(t)) : t === 1 ? "one" : "other";
}
function s(e) {
	return [...e.matchAll(/\{([A-Za-z_]+)\}/g)].map((e) => e[1]).sort().join(",");
}
function c(n, a, o = e) {
	let c = t[n], l = r(a), u = o[l]?.[n], d = {}, f = {};
	for (let [e, t] of Object.entries(c)) {
		let n = u?.[e], r = typeof n == "string" && (n || !t) && s(n) === s(t);
		r && (d[e] = n), (r || !e.includes(".")) && (f[e] = r ? n : t);
	}
	return i.set(f, {
		english: c,
		locale: l,
		available: d
	}), f;
}
function l(e, t, n, r, a) {
	let { english: s, locale: c, available: l } = i.get(e), d = o(c, r), f = `${t}One`;
	return u((r === 1 ? l[f] : void 0) ?? l[`${t}.${d}`] ?? l[n] ?? s[r === 1 ? f : n], a);
}
function u(e, t) {
	return e.replace(/\{([A-Za-z_]+)\}/g, (e, n) => Object.hasOwn(t, n) ? String(t[n]) : e);
}
// src/dom-update.mjs
function d(e, t) {
	let n = String(t ?? "");
	e.textContent !== n && (e.textContent = n);
}
function f(e, t, n) {
	n == null || n === !1 ? e.getAttribute(t) !== null && e.removeAttribute(t) : e.getAttribute(t) !== String(n) && e.setAttribute(t, String(n));
}
function p(e, t) {
	e.disabled !== !!t && (e.disabled = !!t);
}
function m(e, t) {
	let n = new Set(t);
	for (let t of Array.from(e.children)) n.has(t) || e.removeChild(t);
	t.forEach((t, n) => {
		e.children[n] !== t && e.insertBefore(t, e.children[n] ?? null);
	});
}
function h(e, t, n, r, i) {
	let a = /* @__PURE__ */ new Map();
	for (let t of e.children) t.rowKey !== void 0 && a.set(t.rowKey, t);
	let o = t.map((e) => {
		let t = n(e), o = r(e), s = a.get(t);
		return a.delete(t), s && s.rowSignature === o || (s = i(e, () => s.item), s.rowKey = t, s.rowSignature = o), s.item = e, s;
	});
	return m(e, o), o;
}
// src/dom-build.mjs
function g(e, t, n) {
	let r = document.createElement(e);
	return t !== void 0 && (r.textContent = t), n && r.setAttribute("class", n), r;
}
// src/call-link.mjs
var _ = 12e3, v = 5e3;
function y(e) {
	let t = globalThis.RTCRtpSender?.getCapabilities?.("audio")?.codecs;
	if (!t || !e.setCodecPreferences) return;
	let n = ({ mimeType: e }) => ["audio/PCMU", "audio/PCMA"].indexOf(e) >>> 0;
	e.setCodecPreferences([...t].sort((e, t) => n(e) - n(t)));
}
function b(e, t, n, r, { connected: i, ended: a }) {
	let o, s, c, l, u = !1, d = !1, f = [], p = () => {
		d || (d = !0, clearTimeout(h), clearTimeout(l), o?.close(), r.srcObject = null, s?.then((e) => e()).catch(() => {}));
	}, m = () => {
		d || (p(), a());
	}, h = setTimeout(m, _), g = (n) => {
		e.sendMessagePromise({
			type: "camera/webrtc/candidate",
			entity_id: t,
			session_id: c,
			candidate: n.toJSON()
		}).catch(() => {});
	}, b, x = new Promise((e) => {
		b = e;
	}), S = (e) => {
		d || (e.type === "session" ? c = e.session_id : e.type === "answer" ? (u = !0, f.splice(0).forEach(g), o.setRemoteDescription({
			type: "answer",
			sdp: e.answer
		}).then(b, m)) : e.type === "candidate" ? x.then(() => o.addIceCandidate(e.candidate)).catch(() => {}) : e.type === "error" && m());
	};
	return (async () => {
		let { configuration: a } = await e.sendMessagePromise({
			type: "camera/webrtc/get_client_config",
			entity_id: t
		});
		d || (o = new RTCPeerConnection(a), o.ontrack = ({ track: e }) => {
			r.srcObject = new MediaStream([e]), r.play().catch(m);
		}, o.onicecandidate = ({ candidate: e }) => {
			e?.candidate && (u ? g(e) : f.push(e));
		}, o.onconnectionstatechange = () => {
			clearTimeout(l), d || (o.connectionState === "connected" ? (clearTimeout(h), i()) : o.connectionState === "disconnected" ? l = setTimeout(m, v) : o.connectionState === "failed" && m());
		}, y(o.addTransceiver(n.getAudioTracks()[0], {
			direction: "sendrecv",
			streams: [n]
		})), await o.setLocalDescription(), d || await (s = e.subscribeMessage(S, {
			type: "camera/webrtc/offer",
			entity_id: t,
			offer: o.localDescription.sdp
		}, { resubscribe: !1 })));
	})().catch(m), p;
}
// src/broadcast-audio.mjs
var x = 16e3;
x * .04;
function S(e, t) {
	let n = 0, r = 0, i = 0;
	return (a) => {
		let o = [];
		for (let s of a) {
			if (n += s, r += 1, (i += t) < e) continue;
			let a = Math.max(-32768, Math.min(32767, Math.round(n / r * 32768)));
			for (; i >= e; i -= e) o.push(a);
			n = 0, r = 0;
		}
		return Int16Array.from(o);
	};
}
function C(e = 640) {
	let t = new Int16Array(e), n = 0;
	return {
		push(r) {
			let i = [];
			for (let a of r) t[n++] = a, n === e && (i.push(t), t = new Int16Array(e), n = 0);
			return i;
		},
		flush() {
			let r = n ? [t] : [];
			return t = new Int16Array(e), n = 0, r;
		}
	};
}
function w(e, t = /* @__PURE__ */ new Int16Array()) {
	let n = new Uint8Array(1 + t.length * 2);
	n[0] = e;
	let r = new DataView(n.buffer);
	return t.forEach((e, t) => r.setInt16(1 + t * 2, e, !0)), n;
}
Object.freeze({
	repository: "panel-assistant/android",
	commit: "962e08e9af9f89f081404c64ed93f081725a0765",
	sha256: {
		TOKENS_CSS: "0051cccf12549cda666e1bec4257703acb178e5792ad782611ca07065d05dc6b",
		COMPONENTS_CSS: "5d0ca34133e7f2b5d718762904e77ee81f6a3931133d72139d18ab9281968f73",
		ICON_SVG: "7c67447903573a39586503128cf5cab60989f86ba3fdaa45070a1211990278d7",
		NAME_SVG: "62d6cba58c86fd2fe160822da9e8eeb09e1a2157738e63ffb2305c5a87208568"
	}
});
// src/broadcast-card.mjs
var T = "panel-assistant-broadcast", E = [
	"__panelAssistantWebView",
	"__panelMicrophone",
	"__panelMicrophoneState",
	"__panelNotifications",
	"__panelNotificationAdmission",
	"haPaneldV2"
], D = 3 * x / 640, O = 15e3, k = {
	heard: "resultPlayed",
	played: "resultSent",
	muted: "resultMuted",
	offline: "resultOffline",
	interrupted: "resultInterrupted",
	failed: "resultFailed",
	ringing: "ringing",
	answered: "resultEnded",
	declined: "resultDeclined",
	no_answer: "resultNoAnswer",
	busy: "resultBusy",
	unsupported: "resultUnsupported"
}, A = 1e4, j = {
	busy: "panelBusy",
	muted: "panelMuted",
	touch: "nothingSent"
}, M = /* @__PURE__ */ new Set([
	"heard",
	"played",
	"ringing",
	"answered"
]), N = (e) => `url('data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">${e}</svg>`)}')`, P = N("<path d=\"M12 8H4a2 2 0 0 0-2 2v4a2 2 0 0 0 2 2h1v4a1 1 0 0 0 1 1h2a1 1 0 0 0 1-1v-4h3l5 4V4l-5 4m9.500 4c0 1.710-.96 3.260-2.500 4V8c1.530.75 2.500 2.300 2.500 4z\"/>"), F = N("<path d=\"M6.620 10.790c1.440 2.830 3.760 5.150 6.590 6.590l2.200-2.200c.270-.270.670-.360 1.020-.240 1.120.370 2.330.570 3.570.570a1 1 0 0 1 1 1V20a1 1 0 0 1-1 1A17 17 0 0 1 3 4a1 1 0 0 1 1-1h3.500a1 1 0 0 1 1 1c0 1.250.200 2.450.570 3.570.110.350.030.740-.250 1.020z\"/>"), I = N("<path d=\"M5 12.5l4.5 4.5L19 7\" fill=\"none\" stroke=\"#000\" stroke-width=\"2.6\" stroke-linecap=\"round\" stroke-linejoin=\"round\"/>"), L = `<style>
  :host{--line:var(--divider-color,rgba(127,127,127,.4));--fill:var(--primary-color);--live:var(--error-color)}
  @supports (color:color-mix(in srgb,red 10%,blue)){:host{--fill:color-mix(in srgb,var(--primary-color) 80%,#000);--live:color-mix(in srgb,var(--error-color) 88%,#000)}}
  #layout{display:grid;grid-template:"head" "areas" "buttons" "status"/minmax(0,1fr);padding:8px 10px 10px;color:var(--primary-text-color)}
  .head{grid-area:head;display:flex;align-items:center;gap:10px;min-width:0;min-height:32px}
  .mark{flex:none;width:26px}
  .mark svg{display:block;width:100%;height:auto}
  #title{font-size:var(--ha-font-size-m,14px);font-weight:var(--ha-font-weight-medium,500);line-height:1.3;overflow-wrap:anywhere}
  button{font:inherit;cursor:pointer}
  button:disabled{opacity:.5;cursor:default}
  button:focus-visible{outline:2px solid var(--primary-text-color);outline-offset:2px}
  #areas{grid-area:areas;display:grid;grid-template-columns:repeat(auto-fill,minmax(min(140px,100%),1fr));gap:8px;min-width:0;margin-top:6px}
  #areas:empty{display:none}
  #areas button{display:flex;align-items:center;gap:10px;min-width:0;min-height:42px;padding:3px 10px;border-radius:12px;background:none;border:1px solid var(--line);color:var(--secondary-text-color);font-size:14px;line-height:1.2;text-align:start}
  #areas button[aria-pressed=true]{border-color:var(--primary-color);color:var(--primary-text-color)}
  @supports (color:color-mix(in srgb,red 10%,blue)){#areas button[aria-pressed=true]{background:color-mix(in srgb,var(--primary-color) 14%,transparent)}}
  #areas button[aria-pressed=true]:disabled{opacity:1}
  #areas button[aria-pressed=false]:disabled{border-style:dashed;opacity:.7}
  .tick{flex:none;display:grid;place-items:center;box-sizing:border-box;width:20px;height:20px;border:2px solid var(--line);border-radius:50%}
  [aria-pressed=true] .tick{background:var(--fill);border-color:var(--fill)}
  [aria-pressed=true] .tick::before{content:"";width:13px;height:13px;background:var(--text-primary-color,#fff);-webkit-mask:${I} center/contain no-repeat;mask:${I} center/contain no-repeat}
  .words{min-width:0;overflow-wrap:anywhere}
  .words span,.words small{display:block}
  .words small{font-size:12px;color:var(--secondary-text-color)}
  .words .result{font-weight:600;color:var(--primary-text-color)}
  .words .dot::before{content:"";display:inline-block;width:7px;height:7px;margin-inline-end:5px;border-radius:50%;background:var(--warning-color)}
  .words .dot.lost::before{background:var(--error-color)}
  #buttons{grid-area:buttons;display:flex;gap:8px;margin-top:8px}
  #buttons button{display:flex;align-items:center;justify-content:center;gap:8px;min-width:0;min-height:42px;padding:0 16px;border:0;border-radius:999px;background:var(--fill);color:var(--text-primary-color,#fff);font-size:14px;font-weight:500}
  #buttons button::before{content:"";flex:none;width:22px;height:22px;background:currentColor;-webkit-mask:var(--glyph) center/contain no-repeat;mask:var(--glyph) center/contain no-repeat}
  #buttons button[hidden]{display:none}
  #talk{--glyph:${P};flex:1;transition:background-color .15s;touch-action:none;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none;-webkit-tap-highlight-color:transparent}
  #buttons #call{--glyph:${F};border:1px solid var(--primary-color);background:none;color:var(--primary-text-color)}
  #buttons #call[class]{flex:1;border:0;background:var(--live);color:var(--text-primary-color,#fff)}
  #call[class]::before{transform:rotate(135deg)}
  #talk.starting,#talk.finishing{opacity:.7}
  #talk.live{background:var(--live);animation:ring 1.3s ease-out infinite}
  @keyframes ring{from{box-shadow:0 0 0 0 var(--live)}to{box-shadow:0 0 0 10px transparent}}
  .icons #layout{grid-template:"head buttons" "areas areas" "status status"/minmax(0,1fr) auto}
  .icons #buttons{align-self:center;margin:0 0 0 10px}
  .icons #buttons button{flex:none;width:42px;padding:0;gap:0;font-size:0}
  #picture{grid-area:areas;overflow:hidden;margin-top:6px;border-radius:12px}
  #picture:empty,#areas[hidden]{display:none}
  .icons .head{min-height:42px}
  .compact #layout{grid-template:"head areas buttons" "status status status"/auto minmax(0,1fr) auto;padding:6px 10px}
  .compact .head{min-height:42px}
  .compact #title,.compact .tick{display:none}
  .compact #areas{display:block;align-self:center;margin:0 0 0 10px}
  .compact #areas button{min-height:0;padding:0;border:0;background:none;cursor:default}
  .compact #buttons{align-self:center;margin:0 0 0 10px}
  @media (prefers-reduced-motion:reduce){#talk.live{animation:none}}
  #status{grid-area:status;margin:8px 0 0;text-align:center;color:var(--secondary-text-color)}
  #status:empty{display:none}
  .spoken{position:absolute;width:1px;height:1px;margin:0!important;padding:0;overflow:hidden;clip-path:inset(50%)}
</style>
<ha-card id="card">
  <div id="layout">
    <div class="head"><span class="mark" aria-hidden="true"><svg xmlns="http://www.w3.org/2000/svg" viewBox="24 32 60 45">
<path d="M28,32 h52 a4,4 0 0 1 4,4 v37 a4,4 0 0 1 -4,4 h-52 a4,4 0 0 1 -4,-4 v-37 a4,4 0 0 1 4,-4 z" fill="#607D8B"/>
<path d="M29,35 h50 a2,2 0 0 1 2,2 v35 a2,2 0 0 1 -2,2 h-50 a2,2 0 0 1 -2,-2 v-35 a2,2 0 0 1 2,-2 z" fill="#10284A" stroke="#CFD8DC" stroke-width="1"/>
<g transform="translate(42.00,42.50) scale(0.1000)">
<path fill="#F2F4F9" d="M240 224.813C240 233.063 233.25 239.813 225 239.813H15C6.75 239.813 0 233.063 0 224.813V134.813C0 126.563 4.77 115.043 10.61 109.203L109.39 10.423C115.22 4.59304 124.77 4.59304 130.6 10.423L229.39 109.213C235.22 115.043 240 126.573 240 134.823V224.823V224.813Z"/>
<path fill="#18BCF2" d="M229.39 109.203L130.61 10.423C124.78 4.59304 115.23 4.59304 109.4 10.423L10.61 109.203C4.78 115.033 0 126.563 0 134.813V224.813C0 233.063 6.75 239.813 15 239.813H107.27L66.64 199.183C64.55 199.903 62.32 200.313 60 200.313C48.7 200.313 39.5 191.113 39.5 179.813C39.5 168.513 48.7 159.313 60 159.313C71.3 159.313 80.5 168.513 80.5 179.813C80.5 182.143 80.09 184.373 79.37 186.463L111 218.093V102.213C104.2 98.873 99.5 91.893 99.5 83.823C99.5 72.523 108.7 63.323 120 63.323C131.3 63.323 140.5 72.523 140.5 83.823C140.5 91.893 135.8 98.873 129 102.213V183.483L160.46 152.023C159.84 150.063 159.5 147.983 159.5 145.823C159.5 134.523 168.7 125.323 180 125.323C191.3 125.323 200.5 134.523 200.5 145.823C200.5 157.123 191.3 166.323 180 166.323C177.5 166.323 175.12 165.853 172.91 165.033L129 208.943V239.823H225C233.25 239.823 240 233.073 240 224.823V134.823C240 126.573 235.23 115.053 229.39 109.213V109.203Z"/>
</g>
</svg>
</span><span id="title"></span></div>
    <div id="areas" role="group"></div>
    <div id="picture"></div>
    <div id="buttons"><button id="talk" type="button"></button><button id="call" type="button"></button></div>
    <p id="status" aria-live="polite"></p><ul id="results" class="spoken" aria-live="polite"></ul>
  </div>
</ha-card>`, R = () => E.some((e) => e in window), z = (e, t) => window.haPaneldV2?.postMessage(JSON.stringify({
	type: e,
	payload: t
})), B = () => window.isSecureContext && !!navigator.mediaDevices?.getUserMedia, V = null;
function H(e) {
	V === e && (V = null, e.asked && z("broadcastStop")), e.processor && (e.processor.onaudioprocess = null, e.processor.disconnect());
	for (let t of e.stream?.getTracks() ?? []) t.stop();
	e.context?.close().catch(() => {}), e.processor = e.stream = e.context = null;
}
var U = class extends HTMLElement {
	#e;
	#t;
	#n = [];
	#r = !1;
	#i = !1;
	#a;
	#o = c("broadcast", "en");
	#s = null;
	#c = !1;
	#l = null;
	#u = null;
	#d = null;
	#f = /* @__PURE__ */ new Set();
	#p = null;
	#m = null;
	#h = !1;
	#g = null;
	#_ = /* @__PURE__ */ new Map();
	#v = !1;
	#y = (e) => this.shadowRoot.querySelector(`#${e}`);
	static getStubConfig() {
		return {};
	}
	static getConfigForm() {
		let e = c("broadcast", document.documentElement?.lang);
		return {
			schema: [
				{
					name: "title",
					selector: { text: {} }
				},
				{
					name: "areas",
					selector: { area: {
						multiple: !0,
						device: { integration: "panel_assistant" }
					} }
				},
				{
					name: "compact",
					selector: { boolean: {} }
				},
				{
					name: "icons_only",
					selector: { boolean: {} }
				}
			],
			computeLabel: ({ name: t }) => ({
				areas: e.shownAreas,
				compact: e.compact,
				icons_only: e.iconsOnly
			})[t],
			computeHelper: ({ name: t }) => ({
				areas: e.shownAreasHelp,
				compact: e.compactHelp,
				icons_only: e.iconsOnlyHelp
			})[t]
		};
	}
	constructor() {
		super(), this.attachShadow({ mode: "open" }), this.shadowRoot.innerHTML = L;
		let e = this.#y("talk");
		e.addEventListener("pointerdown", (t) => {
			t.button === 0 && (t.preventDefault(), e.setPointerCapture(t.pointerId), this.#N(t.pointerId));
		});
		for (let t of [
			"pointerup",
			"pointercancel",
			"lostpointercapture",
			"blur"
		]) e.addEventListener(t, this.#J);
		e.addEventListener("keydown", (e) => {
			(e.key === " " || e.key === "Enter") && (e.preventDefault(), e.repeat || this.#N());
		}), e.addEventListener("pointermove", (e) => {
			e.pointerType !== "touch" && !(e.buttons & 1) && this.#p && e.pointerId === this.#p.pointer && this.#J();
		}), e.addEventListener("keyup", this.#J), e.addEventListener("contextmenu", (e) => e.preventDefault()), this.#y("call").addEventListener("click", () => {
			this.#m ? this.#B() : this.#I();
		});
	}
	setConfig(e) {
		this.#t = typeof e?.title == "string" ? e.title : void 0, this.#n = Array.isArray(e?.areas) ? e.areas : [], this.#r = e?.compact === !0, this.#i = e?.icons_only === !0, this.#Z();
	}
	getCardSize() {
		return this.#j() ? 2 : 5;
	}
	set hass(e) {
		this.#e = e;
		let t = e.locale?.language ?? e.language;
		t !== this.#a && (this.#a = t, this.#o = c("broadcast", t), this.#Z()), this.#b();
	}
	connectedCallback() {
		this.#b();
	}
	disconnectedCallback() {
		this.#J(), this.#B(), this.#v && this.#x("removeEventListener"), this.#v = !1, this.#l?.subscription.then((e) => e()).catch(() => {}), this.#l = null, clearTimeout(this.#d);
	}
	#b() {
		this.#v || !this.#e || !this.isConnected || (this.#v = !0, this.#x("addEventListener"), this.#w(), z("broadcastQuery"));
	}
	#x(e) {
		window.haPaneldV2?.[e]("message", this.#V), this.#e.connection[e]("ready", this.#w), this.#e.connection[e]("disconnected", this.#C), document[e]("visibilitychange", this.#S);
		for (let t of ["pagehide", "blur"]) window[e](t, this.#J);
	}
	#S = () => {
		document.visibilityState === "hidden" ? this.#J() : z("broadcastQuery");
	};
	#C = () => {
		this.#l = null, this.#p && this.#Y(["connectionLost"]), this.#B(["connectionLost"]);
	};
	#w = () => {
		let { connection: e } = this.#e;
		if (this.#l || e.connected === !1) return;
		let t = this.#l = {}, n = "panel_assistant/broadcast/rooms", r = (e) => {
			if (this.#l !== t) return;
			if (e?.kind === "ended") {
				this.#l = null, this.#w();
				return;
			}
			let n = this.#p ?? this.#m;
			n ? n.nextRooms = e : this.#T(e);
		};
		t.subscription = e.subscribeMessage(r, {
			type: n,
			subscribe: !0
		}, { resubscribe: !1 }), t.subscription.catch((e) => {
			if (this.#l === t) {
				if (e?.code === "invalid_format") return this.#e.callWS({ type: n }).then(r);
				throw e;
			}
		}).catch(() => {
			this.#l === t && (r(null), this.#l = null);
		});
	};
	#T(e) {
		e !== void 0 && (this.#s = e, this.#c = e === null), this.#g?.[0] === "pickRoom" && (this.#c || this.#E()?.some((e) => this.#M(e))) && (this.#g = null), this.#Z();
	}
	#E() {
		return this.#s?.filter((e) => e.id !== this.#u && (!this.#n.length || this.#n.includes(e.area?.id)));
	}
	#D(e) {
		return e.area ? `area:${e.area.id}` : e.id;
	}
	#O() {
		let e = /* @__PURE__ */ new Map();
		for (let t of this.#E() ?? []) {
			let n = this.#D(t);
			e.has(n) || e.set(n, {
				key: n,
				name: t.area?.name ?? t.name,
				rooms: []
			}), e.get(n).rooms.push(t);
		}
		return [...e.values()].sort((e, t) => e.name.localeCompare(t.name));
	}
	#k({ key: e, rooms: t }) {
		let n = this.#o, r = this.#_.get(e), i = r?.size === t.length && t.every((e) => r.has(e.id)), a = t.map((e) => ({
			room: e,
			result: i ? r.get(e.id) : e.available ? null : "offline"
		})).filter(({ result: e }) => e), o = a.filter(({ result: e }) => !M.has(e)), s = (e) => n[k[e]];
		return {
			ended: i,
			text: o.length ? o.length === t.length && o.every(({ result: e }) => e === o[0].result) ? s(o[0].result) : o.map(({ room: e, result: t }) => u(n.result, {
				room: e.name,
				result: s(t)
			})).join(", ") : i ? s([
				"ringing",
				"answered",
				"played",
				"heard"
			].find((e) => a.some(({ result: t }) => t === e))) : l(n, "panels", "panels", t.length, { count: t.length }),
			look: i ? `result${o.length ? " dot" : ""}${o.some(({ result: e }) => e !== "muted") ? " lost" : ""}` : null
		};
	}
	#A() {
		return R() ? !!this.#u : B();
	}
	#j() {
		return this.#r && this.#O().length < 2;
	}
	#M(e) {
		return e.available && (this.#j() || !this.#f.has(this.#D(e)));
	}
	#N(e = null) {
		let t = this.#p?.phase === "finishing";
		if (this.#p && !t || this.#m || !this.#e || !this.#A()) return;
		if (t || V) {
			this.#g = [V && this.#u ? "panelBusy" : "nothingSent"], this.#Z();
			return;
		}
		let n = this.#P("nothingSent");
		if (n) {
			let { connection: t } = this.#e;
			this.#p = {
				phase: "starting",
				pointer: e,
				...n,
				connection: t,
				source: this.#u,
				pending: [],
				framer: C(),
				frames: 0,
				maxSeconds: 60
			}, this.#p.source ? (V = this.#p, this.#W(this.#p)) : (this.#p.context = new AudioContext(), this.#p.context.resume().catch(() => {}), this.#U(this.#p));
		}
		this.#Z();
	}
	#P(e) {
		this.#_.clear();
		let t = this.#E();
		if (!t?.length) return this.#g = t || this.#c ? null : [e], this.#c && this.#w(), null;
		let n = t.filter((e) => this.#M(e));
		return this.#g = n.length ? this.#e.connection.connected === !1 ? ["connectionLost"] : null : ["pickRoom"], this.#g ? null : {
			rooms: n,
			groups: this.#O().filter((e) => e.rooms.some((e) => n.includes(e)))
		};
	}
	#F() {
		return R() ? !!this.#u && this.#h : B();
	}
	async #I() {
		if (this.#p || V || !this.#e || !this.#F()) return;
		let e = this.#P("callFailed");
		if (e) {
			let t = V = this.#m = {
				phase: "calling",
				...e,
				connection: this.#e.connection,
				source: this.#u
			};
			if (t.source) z("callStart");
			else {
				t.player = new Audio(), this.#Z();
				try {
					t.stream = await navigator.mediaDevices.getUserMedia({ audio: {
						echoCancellation: !0,
						noiseSuppression: !0,
						autoGainControl: !0
					} });
				} catch {
					this.#m === t && this.#B(["microphoneFailed"]);
					return;
				}
				if (this.#m !== t) {
					for (let e of t.stream.getTracks()) e.stop();
					return;
				}
				this.#L(t);
			}
		}
		this.#Z();
	}
	#L(e) {
		e.subscription = e.connection.subscribeMessage((t) => this.#R(e, t), {
			type: "panel_assistant/call/start",
			rooms: e.rooms.map((e) => e.id),
			...e.source && { source: e.source }
		}, { resubscribe: !1 }), e.subscription.catch((t) => {
			this.#m === e && this.#B([t?.code === "busy" ? "callBusy" : "callFailed"]);
		});
	}
	#R(e, t) {
		if (this.#m === e) {
			if (t.kind === "answered") Object.assign(e, {
				phase: "connecting",
				name: t.name
			}), this.#_.clear(), t.camera && this.#z(e, t.camera), e.source ? z("callTalk", { camera: t.intercom }) : e.close = b(e.connection, t.intercom, e.stream, e.player, {
				connected: () => {
					e.phase = "talking", this.#Z();
				},
				ended: () => this.#B([e.phase === "talking" ? "callLost" : "callFailed"])
			});
			else {
				let n = Object.values(t.rooms).includes("answered");
				for (let { key: r, rooms: i } of e.groups) {
					let e = i.map((e) => [e.id, t.rooms[e.id] ?? "offline"]);
					n ? e.some(([, e]) => e === "answered") && this.#_.set(r, new Map(e.map(([e]) => [e, "answered"]))) : this.#_.set(r, new Map(e));
				}
				t.kind === "end" && this.#B();
			}
			this.#Z();
		}
	}
	async #z(e, t) {
		try {
			let n = this.#e, [r, i] = await Promise.all([window.loadCardHelpers(), n.callApi("GET", `states/${t}`)]), a = await r.createCardElement({
				type: "picture-entity",
				entity: t,
				camera_view: "live",
				show_name: !1,
				show_state: !1,
				tap_action: { action: "none" },
				hold_action: { action: "none" }
			});
			a.hass = Object.create(n, { states: { value: {
				...n.states,
				[t]: i
			} } }), this.#m === e && this.#y("picture").replaceChildren(a);
		} catch {}
	}
	#B(e = null) {
		let t = this.#m;
		if (t) {
			this.#m = null, V = null, this.#g = e, t.source && z("callStop"), t.close?.();
			for (let e of t.stream?.getTracks() ?? []) e.stop();
			t.subscription?.then((e) => e()).catch(() => {}), this.#y("picture").replaceChildren(), this.isConnected && this.#T(t.nextRooms);
		}
	}
	#V = ({ data: e }) => {
		let t = JSON.parse(e), n = this.#p;
		if (t.type === "broadcastState") this.#u = t.room, this.#h = t.calls === !0, clearTimeout(this.#d), !t.room && this.#v && (this.#d = setTimeout(() => z("broadcastQuery"), A)), this.#Z();
		else if (t.type.startsWith("call")) this.#H(t);
		else if (n?.asked) {
			if (t.type === "broadcastTalk" && n.phase === "starting") {
				if (t.ok) {
					n.phase = "live", this.#Z();
					return;
				}
				V = null, this.#Y([j[t.reason] ?? "startFailed"]);
			} else t.type === "broadcastEnded" && n.phase === "live" && (V = null, this.#J());
		}
	};
	#H(e) {
		let t = this.#m;
		t?.source && (e.type === "callStart" && e.ok ? t.subscription || this.#L(t) : e.type === "callConnected" ? (t.phase = "talking", this.#Z()) : this.#B(e.reason === "hung_up" ? null : [j[e.reason] ?? (t.phase === "talking" ? "callLost" : "callFailed")]));
	}
	async #U(e) {
		try {
			if (e.stream = await navigator.mediaDevices.getUserMedia({ audio: {
				channelCount: 1,
				echoCancellation: !0,
				noiseSuppression: !0,
				autoGainControl: !0
			} }), this.#p !== e) {
				H(e);
				return;
			}
			let { context: t } = e, n = S(t.sampleRate, x), r = e.processor = t.createScriptProcessor(4096, 1, 1), i = t.createGain();
			i.gain.value = 0, r.onaudioprocess = (t) => this.#G(e, n(t.inputBuffer.getChannelData(0))), t.createMediaStreamSource(e.stream).connect(r), r.connect(i), i.connect(t.destination);
		} catch {
			this.#p === e && this.#Y(["microphoneFailed"]);
		}
	}
	#W(e) {
		e.subscription = e.connection.subscribeMessage((t) => this.#q(e, t), {
			type: "panel_assistant/broadcast/start",
			rooms: e.rooms.map((e) => e.id),
			...e.source && { source: e.source }
		}, { resubscribe: !1 }), e.subscription.catch((t) => {
			this.#p === e && this.#Y([j[t?.code] ?? "startFailed"]);
		});
	}
	#G(e, t) {
		e.phase === "starting" && (e.phase = "live", this.#W(e), this.#Z());
		let n = e.framer.push(t);
		e.frames += n.length, e.pending.push(...n), this.#K(e), e.pending.length > D && e.pending.splice(0, e.pending.length - D), e.frames * 640 >= e.maxSeconds * 16e3 && (this.#g = ["limitReached", { seconds: e.maxSeconds }], this.#J());
	}
	#K(e) {
		if (e.handler === void 0) return;
		let { socket: t } = e.connection;
		for (let n of e.pending.splice(0)) t.send(w(e.handler, n));
		e.phase === "finishing" && t.send(w(e.handler));
	}
	#q(e, t) {
		if (this.#p === e) {
			if (t.kind === "ready") e.handler = t.handler, e.maxSeconds = t.max_seconds, e.source && (e.asked = !0, z("broadcastTalk")), this.#K(e);
			else if (t.kind === "end" && Object.values(t.rooms).includes("unheard")) this.#Y([e.frames * 640 < 16e3 ? "nothingSent" : "microphoneFailed"]);
			else if (t.kind === "end") {
				let n = (n) => e.rooms.includes(n) ? t.heard?.includes(n.id) ? "heard" : k[t.rooms[n.id]] ? t.rooms[n.id] : "failed" : "offline";
				for (let { key: t, rooms: r } of e.groups) this.#_.set(t, new Map(r.map((e) => [e.id, n(e)])));
				this.#Y(this.#g);
			}
		}
	}
	#J = () => {
		let e = this.#p;
		e && e.phase !== "finishing" && (e.phase === "starting" ? this.#Y(["nothingSent"]) : (e.phase = "finishing", H(e), e.pending.push(...e.framer.flush()), e.timer = setTimeout(() => this.#Y(["noResult"]), O), this.#K(e), this.#Z()));
	};
	#Y(e) {
		let t = this.#p;
		this.#p = null, this.#g = e, clearTimeout(t.timer), H(t), t.subscription?.then((e) => e()).catch(() => {}), this.#T(t.nextRooms);
	}
	#X() {
		let e = this.#o;
		if (!this.#p && !this.#m) {
			if (!this.#A()) return R() ? e.panelApp : e.needsHttps;
			if (!this.#g && !this.#s && this.#c) return e.roomsFailed;
			let t = this.#E(), n = this.#g?.[0] === "pickRoom";
			if ((!this.#g || n) && t?.length === 0) return this.#n.length && this.#s.length ? e.noneShown : e.noRooms;
			if (n && !t.some((e) => e.available)) return u(e.result, {
				room: this.#O().map((e) => e.name).join(", "),
				result: e.resultOffline
			});
		}
		return this.#g ? u(e[this.#g[0]], this.#g[1] ?? {}) : "";
	}
	#Z() {
		let e = this.#o;
		f(this.#y("areas"), "aria-label", e.rooms);
		let t = this.#O(), n = this.#j(), r = this.#m, i = !!r && r.phase !== "calling";
		f(this.#y("card"), "class", [n && !i && "compact", this.#i && "icons"].filter(Boolean).join(" ") || null);
		let a = h(this.#y("areas"), t, (e) => e.key, (e) => e.name, (e, t) => {
			let n = g("button");
			return n.setAttribute("type", "button"), n.words = g("span", void 0, "words"), n.line = g("small"), n.words.append(g("span", e.name), n.line), n.append(g("span", void 0, "tick"), n.words), n.addEventListener("click", () => {
				let { key: e, rooms: n } = t();
				this.#p || this.#m || this.#j() || !n.some((e) => e.available) || (this.#f.delete(e) || this.#f.add(e), this.#g = null, this.#_.clear(), this.#Z());
			}), n;
		}), o = (this.#p ?? r)?.rooms;
		for (let e of a) {
			let { rooms: t } = e.item, { text: r, look: i } = this.#k(e.item);
			d(e.line, r), f(e.line, "class", i), f(e, "aria-pressed", String(t.some((e) => o ? o.some(({ id: t }) => t === e.id) : this.#M(e)))), p(e, n || !!o || !t.some((e) => e.available));
		}
		let s = this.#y("talk"), c = (this.#p ?? r)?.phase;
		d(this.#y("title"), (r?.phase === "talking" ? r.name : (this.#i || i) && e[c]) || (this.#t ?? e.heading)), d(s, e[this.#p?.phase ?? "idle"]), f(s, "title", this.#i ? e.idle : null), f(s, "class", this.#p?.phase), s.hidden = !!r, this.#y("areas").hidden = i;
		let l = this.#y("call"), m = e[r ? i ? "hangUp" : "cancelCall" : "call"];
		d(l, m), f(l, "title", this.#i ? m : null), f(l, "class", r ? "live" : null), p(l, !r && (!this.#F() || !!this.#p)), l.hidden = R() && !this.#h, p(s, !this.#A());
		let _ = this.#X();
		d(this.#y("status"), _ || e[c]), f(this.#y("status"), "class", !_ && c ? "spoken" : null);
		let v = t.map((e) => ({
			name: e.name,
			key: e.key,
			...this.#k(e)
		})).filter((e) => e.ended);
		h(this.#y("results"), v, (e) => e.key, (e) => `${e.name}: ${e.text}`, (t) => g("li", u(e.result, {
			room: t.name,
			result: t.text
		})));
	}
};
if (customElements.whenDefined("home-assistant").then(() => {
	customElements.get(T) || customElements.define(T, U);
}), window.customCards ??= [], !window.customCards.some((e) => e.type === T)) {
	let { heading: e, description: t } = c("broadcast", document.documentElement?.lang);
	window.customCards.push({
		type: T,
		name: e,
		description: t,
		preview: !0
	});
}
export { E as PANEL_APP_GLOBALS };
