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
		result: "{room}: {result}",
		resultPlayed: "Played",
		resultSent: "Sent",
		resultMuted: "Muted",
		resultOffline: "Offline",
		resultInterrupted: "Interrupted",
		resultFailed: "Did not play",
		shownAreas: "Areas on this card",
		shownAreasHelp: "Leave empty to show every area with a panel.",
		compact: "Compact",
		compactHelp: "When the card shows only one area, put it and the button on one line."
	} },
	cs: { broadcast: {
		heading: "Panel Assistant Hlášení",
		description: "Podržte tlačítko a promluvte k lidem u panelů ve vaší domácnosti.",
		rooms: "Místnosti",
		panels: "Panely: {count}",
		"panels.few": "{count} panely",
		panelsOne: "{count} panel",
		noRooms: "Zatím nejsou k dispozici žádné panely pro hlášení.",
		noneShown: "The areas chosen for this card have no other panels.",
		roomsFailed: "Místnosti se nepodařilo načíst. Stisknutím tlačítka to zkuste znovu.",
		pickRoom: "Nejprve vyberte alespoň jednu místnost.",
		idle: "Podržte a mluvte",
		starting: "Spouštění…",
		live: "Teď mluvte",
		finishing: "Dokončování…",
		needsHttps: "Mikrofon funguje, jen když otevřete Home Assistant přes HTTPS.",
		panelApp: "Z tohoto panelu zatím nelze odesílat hlášení.",
		panelBusy: "This panel's speaker or microphone is in use. Try again in a moment.",
		panelMuted: "This panel's microphone is muted.",
		microphoneFailed: "Mikrofon se nepodařilo použít. Ověřte, že je připojený a tento prohlížeč má oprávnění ho používat.",
		nothingSent: "Nic se neodeslalo. Při mluvení držte tlačítko stisknuté.",
		startFailed: "Hlášení se nepodařilo spustit. Zkuste to znovu.",
		connectionLost: "Spojení s Home Assistant se přerušilo. Až se obnoví, zkuste to znovu.",
		limitReached: "Vypršel časový limit ({seconds} s).",
		noResult: "Z místností nepřišel žádný výsledek.",
		result: "{room}: {result}",
		resultPlayed: "Played",
		resultSent: "Odesláno",
		resultMuted: "Muted",
		resultOffline: "Offline",
		resultInterrupted: "Přerušeno",
		resultFailed: "Nepřehrálo se",
		shownAreas: "Areas on this card",
		shownAreasHelp: "Leave empty to show every area with a panel.",
		compact: "Compact",
		compactHelp: "When the card shows only one area, put it and the button on one line."
	} },
	da: { broadcast: {
		heading: "Panel Assistant Fællesbesked",
		description: "Hold en knap nede, og tal til panelerne i dit hjem.",
		rooms: "Rum",
		panels: "{count} paneler",
		panelsOne: "{count} panel",
		noRooms: "Der er endnu ingen paneler at sende fællesbeskeder til.",
		noneShown: "The areas chosen for this card have no other panels.",
		roomsFailed: "Rummene kunne ikke indlæses. Tryk på knappen for at prøve igen.",
		pickRoom: "Vælg mindst ét rum først.",
		idle: "Hold nede for at tale",
		starting: "Starter …",
		live: "Tal nu",
		finishing: "Afslutter …",
		needsHttps: "Mikrofonen virker kun, når Home Assistant åbnes via HTTPS.",
		panelApp: "Det er endnu ikke muligt at sende fra dette panel.",
		panelBusy: "This panel's speaker or microphone is in use. Try again in a moment.",
		panelMuted: "This panel's microphone is muted.",
		microphoneFailed: "Mikrofonen kunne ikke bruges. Tjek, at der er tilsluttet en mikrofon, og at browseren har tilladelse til at bruge den.",
		nothingSent: "Der blev ikke sendt noget. Hold knappen nede, mens du taler.",
		startFailed: "Udsendelsen kunne ikke starte. Prøv igen.",
		connectionLost: "Forbindelsen til Home Assistant blev afbrudt. Prøv igen, når forbindelsen er tilbage.",
		limitReached: "Tidsgrænsen på {seconds} sekunder er nået.",
		noResult: "Der kom ingen resultater fra rummene.",
		result: "{room}: {result}",
		resultPlayed: "Played",
		resultSent: "Sendt",
		resultMuted: "Muted",
		resultOffline: "Offline",
		resultInterrupted: "Afbrudt",
		resultFailed: "Ikke afspillet",
		shownAreas: "Areas on this card",
		shownAreasHelp: "Leave empty to show every area with a panel.",
		compact: "Compact",
		compactHelp: "When the card shows only one area, put it and the button on one line."
	} },
	de: { broadcast: {
		heading: "Panel Assistant Durchsage",
		description: "Halte eine Taste gedrückt und sprich über die Panels in deinem Zuhause.",
		rooms: "Räume",
		panels: "{count} Panels",
		panelsOne: "{count} Panel",
		noRooms: "Es gibt noch keine Panels für Durchsagen.",
		noneShown: "The areas chosen for this card have no other panels.",
		roomsFailed: "Die Räume konnten nicht geladen werden. Drücke die Taste für einen neuen Versuch.",
		pickRoom: "Wähle zuerst mindestens einen Raum aus.",
		idle: "Zum Sprechen gedrückt halten",
		starting: "Wird gestartet…",
		live: "Jetzt sprechen",
		finishing: "Wird abgeschlossen…",
		needsHttps: "Das Mikrofon funktioniert nur, wenn du Home Assistant über HTTPS öffnest.",
		panelApp: "Von diesem Panel aus kannst du noch keine Durchsagen senden.",
		panelBusy: "This panel's speaker or microphone is in use. Try again in a moment.",
		panelMuted: "This panel's microphone is muted.",
		microphoneFailed: "Das Mikrofon konnte nicht verwendet werden. Prüfe, ob ein Mikrofon angeschlossen ist und dieser Browser darauf zugreifen darf.",
		nothingSent: "Es wurde nichts gesendet. Halte die Taste beim Sprechen gedrückt.",
		startFailed: "Die Durchsage konnte nicht gestartet werden. Versuche es erneut.",
		connectionLost: "Die Verbindung zu Home Assistant wurde unterbrochen. Versuche es erneut, sobald die Verbindung wiederhergestellt ist.",
		limitReached: "Die Höchstdauer von {seconds} Sekunden wurde erreicht.",
		noResult: "Aus den Räumen kam keine Rückmeldung.",
		result: "{room}: {result}",
		resultPlayed: "Played",
		resultSent: "Gesendet",
		resultMuted: "Muted",
		resultOffline: "Offline",
		resultInterrupted: "Unterbrochen",
		resultFailed: "Nicht abgespielt",
		shownAreas: "Areas on this card",
		shownAreasHelp: "Leave empty to show every area with a panel.",
		compact: "Compact",
		compactHelp: "When the card shows only one area, put it and the button on one line."
	} },
	es: { broadcast: {
		heading: "Panel Assistant Anuncio",
		description: "Mantén pulsado un botón y habla a través de los paneles de tu casa.",
		rooms: "Habitaciones",
		panels: "{count} paneles",
		panelsOne: "{count} panel",
		noRooms: "Aún no hay paneles a los que enviar anuncios.",
		noneShown: "The areas chosen for this card have no other panels.",
		roomsFailed: "No se pudieron cargar las habitaciones. Pulsa el botón para volver a intentarlo.",
		pickRoom: "Elige primero al menos una habitación.",
		idle: "Mantén pulsado para hablar",
		starting: "Iniciando…",
		live: "Habla ahora",
		finishing: "Finalizando…",
		needsHttps: "El micrófono solo funciona si abres Home Assistant mediante HTTPS.",
		panelApp: "Aún no se pueden enviar anuncios desde este panel.",
		panelBusy: "This panel's speaker or microphone is in use. Try again in a moment.",
		panelMuted: "This panel's microphone is muted.",
		microphoneFailed: "No se pudo usar el micrófono. Comprueba que haya uno conectado y que este navegador tenga permiso para usarlo.",
		nothingSent: "No se envió nada. Mantén pulsado el botón mientras hablas.",
		startFailed: "No se pudo iniciar el anuncio. Vuelve a intentarlo.",
		connectionLost: "Se perdió la conexión con Home Assistant. Vuelve a intentarlo cuando se restablezca.",
		limitReached: "Se alcanzó el límite de {seconds} segundos.",
		noResult: "Ninguna habitación devolvió un resultado.",
		result: "{room}: {result}",
		resultPlayed: "Played",
		resultSent: "Enviado",
		resultMuted: "Muted",
		resultOffline: "Sin conexión",
		resultInterrupted: "Interrumpido",
		resultFailed: "No se reprodujo",
		shownAreas: "Areas on this card",
		shownAreasHelp: "Leave empty to show every area with a panel.",
		compact: "Compact",
		compactHelp: "When the card shows only one area, put it and the button on one line."
	} },
	fi: { broadcast: {
		heading: "Panel Assistant Kuulutus",
		description: "Pidä painiketta painettuna ja kuuluta kotisi paneelien kautta.",
		rooms: "Huoneet",
		panels: "{count} paneelia",
		panelsOne: "{count} paneeli",
		noRooms: "Kuulutusta ei voi vielä lähettää yhdellekään paneelille.",
		noneShown: "The areas chosen for this card have no other panels.",
		roomsFailed: "Huoneita ei voitu ladata. Yritä uudelleen painamalla painiketta.",
		pickRoom: "Valitse ensin vähintään yksi huone.",
		idle: "Pidä pohjassa ja puhu",
		starting: "Käynnistetään…",
		live: "Puhu nyt",
		finishing: "Viimeistellään…",
		needsHttps: "Mikrofoni toimii vain, kun Home Assistant avataan HTTPS-yhteydellä.",
		panelApp: "Tästä paneelista ei vielä voi lähettää kuulutuksia.",
		panelBusy: "This panel's speaker or microphone is in use. Try again in a moment.",
		panelMuted: "This panel's microphone is muted.",
		microphoneFailed: "Mikrofonia ei voitu käyttää. Tarkista, että mikrofoni on liitetty ja että selain saa käyttää sitä.",
		nothingSent: "Mitään ei lähetetty. Pidä painiketta painettuna puhuessasi.",
		startFailed: "Kuulutuksen aloittaminen epäonnistui. Yritä uudelleen.",
		connectionLost: "Yhteys Home Assistantiin katkesi. Yritä uudelleen, kun yhteys palautuu.",
		limitReached: "{seconds} sekunnin aikaraja täyttyi.",
		noResult: "Huoneista ei saatu tuloksia.",
		result: "{room}: {result}",
		resultPlayed: "Played",
		resultSent: "Lähetetty",
		resultMuted: "Muted",
		resultOffline: "Ei yhteyttä",
		resultInterrupted: "Keskeytyi",
		resultFailed: "Ei toistettu",
		shownAreas: "Areas on this card",
		shownAreasHelp: "Leave empty to show every area with a panel.",
		compact: "Compact",
		compactHelp: "When the card shows only one area, put it and the button on one line."
	} },
	fr: { broadcast: {
		heading: "Panel Assistant Annonce",
		description: "Maintenez le bouton enfoncé pour parler via les panneaux de votre domicile.",
		rooms: "Pièces",
		panels: "{count} panneaux",
		panelsOne: "{count} panneau",
		noRooms: "Aucun panneau ne peut encore recevoir d’annonce.",
		noneShown: "The areas chosen for this card have no other panels.",
		roomsFailed: "Impossible de charger les pièces. Appuyez sur le bouton pour réessayer.",
		pickRoom: "Choisissez d’abord au moins une pièce.",
		idle: "Maintenir enfoncé pour parler",
		starting: "Démarrage…",
		live: "Parlez maintenant",
		finishing: "Finalisation…",
		needsHttps: "Le micro ne fonctionne que si vous ouvrez Home Assistant via HTTPS.",
		panelApp: "L’envoi depuis ce panneau n’est pas encore disponible.",
		panelBusy: "This panel's speaker or microphone is in use. Try again in a moment.",
		panelMuted: "This panel's microphone is muted.",
		microphoneFailed: "Impossible d’utiliser le micro. Vérifiez qu’un micro est connecté et que ce navigateur est autorisé à l’utiliser.",
		nothingSent: "Rien n’a été envoyé. Maintenez le bouton enfoncé pendant que vous parlez.",
		startFailed: "Impossible de lancer l’annonce. Réessayez.",
		connectionLost: "Connexion à Home Assistant perdue. Réessayez une fois la connexion rétablie.",
		limitReached: "La limite de {seconds} secondes a été atteinte.",
		noResult: "Aucune pièce n’a renvoyé de résultat.",
		result: "{room} : {result}",
		resultPlayed: "Played",
		resultSent: "Envoyée",
		resultMuted: "Muted",
		resultOffline: "Hors ligne",
		resultInterrupted: "Interrompue",
		resultFailed: "Lecture impossible",
		shownAreas: "Areas on this card",
		shownAreasHelp: "Leave empty to show every area with a panel.",
		compact: "Compact",
		compactHelp: "When the card shows only one area, put it and the button on one line."
	} },
	hu: { broadcast: {
		heading: "Panel Assistant Bemondás",
		description: "Tartsa nyomva a gombot, és beszéljen az otthonában lévő paneleken keresztül.",
		rooms: "Helyiségek",
		panels: "{count} panel",
		panelsOne: "{count} panel",
		noRooms: "Még nincs olyan panel, amelyre bemondást küldhetne.",
		noneShown: "The areas chosen for this card have no other panels.",
		roomsFailed: "Nem sikerült betölteni a helyiségeket. Az újrapróbálkozáshoz nyomja meg a gombot.",
		pickRoom: "Először válasszon ki legalább egy helyiséget.",
		idle: "Beszédhez tartsa nyomva",
		starting: "Indítás…",
		live: "Most beszéljen",
		finishing: "Befejezés…",
		needsHttps: "A mikrofon csak akkor működik, ha HTTPS-en keresztül nyitja meg a Home Assistant felületét.",
		panelApp: "Erről a panelről még nem lehet bemondást küldeni.",
		panelBusy: "This panel's speaker or microphone is in use. Try again in a moment.",
		panelMuted: "This panel's microphone is muted.",
		microphoneFailed: "Nem sikerült használni a mikrofont. Ellenőrizze, hogy csatlakoztatva van-e, és hogy a böngésző használhatja-e.",
		nothingSent: "Nem történt küldés. Beszéd közben tartsa nyomva a gombot.",
		startFailed: "Nem sikerült elindítani a bemondást. Próbálja újra.",
		connectionLost: "Megszakadt a kapcsolat a Home Assistant rendszerrel. Ha helyreáll, próbálja újra.",
		limitReached: "Lejárt az időkeret ({seconds} másodperc).",
		noResult: "Egyik helyiségből sem érkezett visszajelzés.",
		result: "{room}: {result}",
		resultPlayed: "Played",
		resultSent: "Elküldve",
		resultMuted: "Muted",
		resultOffline: "Offline",
		resultInterrupted: "Megszakítva",
		resultFailed: "Nem sikerült lejátszani",
		shownAreas: "Areas on this card",
		shownAreasHelp: "Leave empty to show every area with a panel.",
		compact: "Compact",
		compactHelp: "When the card shows only one area, put it and the button on one line."
	} },
	it: { broadcast: {
		heading: "Panel Assistant Annuncio",
		description: "Tieni premuto un pulsante e parla attraverso i pannelli di casa.",
		rooms: "Stanze",
		panels: "{count} pannelli",
		panelsOne: "{count} pannello",
		noRooms: "Non ci sono ancora pannelli a cui inviare annunci.",
		noneShown: "The areas chosen for this card have no other panels.",
		roomsFailed: "Impossibile caricare le stanze. Premi il pulsante per riprovare.",
		pickRoom: "Scegli prima almeno una stanza.",
		idle: "Tieni premuto per parlare",
		starting: "Avvio…",
		live: "Parla ora",
		finishing: "Conclusione in corso…",
		needsHttps: "Il microfono funziona solo se apri Home Assistant tramite HTTPS.",
		panelApp: "Non è ancora possibile inviare annunci da questo pannello.",
		panelBusy: "This panel's speaker or microphone is in use. Try again in a moment.",
		panelMuted: "This panel's microphone is muted.",
		microphoneFailed: "Impossibile usare il microfono. Verifica che ne sia collegato uno e che il browser sia autorizzato a usarlo.",
		nothingSent: "Non è stato inviato nulla. Tieni premuto il pulsante mentre parli.",
		startFailed: "Impossibile avviare l’annuncio. Riprova.",
		connectionLost: "Connessione a Home Assistant persa. Riprova quando viene ripristinata.",
		limitReached: "È stato raggiunto il limite di {seconds} secondi.",
		noResult: "Nessuna stanza ha restituito un risultato.",
		result: "{room}: {result}",
		resultPlayed: "Played",
		resultSent: "Inviato",
		resultMuted: "Muted",
		resultOffline: "Offline",
		resultInterrupted: "Interrotto",
		resultFailed: "Non riprodotto",
		shownAreas: "Areas on this card",
		shownAreasHelp: "Leave empty to show every area with a panel.",
		compact: "Compact",
		compactHelp: "When the card shows only one area, put it and the button on one line."
	} },
	nb: { broadcast: {
		heading: "Panel Assistant Fellesmelding",
		description: "Hold inne en knapp og snakk til panelene i hjemmet ditt.",
		rooms: "Rom",
		panels: "{count} paneler",
		panelsOne: "{count} panel",
		noRooms: "Det er ingen paneler å sende fellesmeldinger til ennå.",
		noneShown: "The areas chosen for this card have no other panels.",
		roomsFailed: "Kunne ikke laste inn rommene. Trykk på knappen for å prøve igjen.",
		pickRoom: "Velg minst ett rom først.",
		idle: "Hold inne for å snakke",
		starting: "Starter …",
		live: "Snakk nå",
		finishing: "Avslutter …",
		needsHttps: "Mikrofonen virker bare når Home Assistant åpnes via HTTPS.",
		panelApp: "Det er ennå ikke mulig å sende fra dette panelet.",
		panelBusy: "This panel's speaker or microphone is in use. Try again in a moment.",
		panelMuted: "This panel's microphone is muted.",
		microphoneFailed: "Kunne ikke bruke mikrofonen. Sjekk at en mikrofon er koblet til, og at nettleseren har tillatelse til å bruke den.",
		nothingSent: "Ingenting ble sendt. Hold knappen inne mens du snakker.",
		startFailed: "Kunne ikke starte sendingen. Prøv igjen.",
		connectionLost: "Mistet forbindelsen til Home Assistant. Prøv igjen når forbindelsen er tilbake.",
		limitReached: "Tidsgrensen på {seconds} sekunder er nådd.",
		noResult: "Ingen resultater kom tilbake fra rommene.",
		result: "{room}: {result}",
		resultPlayed: "Played",
		resultSent: "Sendt",
		resultMuted: "Muted",
		resultOffline: "Frakoblet",
		resultInterrupted: "Avbrutt",
		resultFailed: "Ikke avspilt",
		shownAreas: "Areas on this card",
		shownAreasHelp: "Leave empty to show every area with a panel.",
		compact: "Compact",
		compactHelp: "When the card shows only one area, put it and the button on one line."
	} },
	nl: { broadcast: {
		heading: "Panel Assistant Omroepbericht",
		description: "Houd een knop ingedrukt en spreek via de panelen in je huis.",
		rooms: "Kamers",
		panels: "{count} panelen",
		panelsOne: "{count} paneel",
		noRooms: "Er zijn nog geen panelen om een omroepbericht naar te sturen.",
		noneShown: "The areas chosen for this card have no other panels.",
		roomsFailed: "De kamers konden niet worden geladen. Druk op de knop om het opnieuw te proberen.",
		pickRoom: "Kies eerst minstens één kamer.",
		idle: "Ingedrukt houden om te praten",
		starting: "Starten…",
		live: "Spreek nu",
		finishing: "Afronden…",
		needsHttps: "De microfoon werkt alleen als je Home Assistant via HTTPS opent.",
		panelApp: "Je kunt vanaf dit paneel nog geen omroepberichten versturen.",
		panelBusy: "This panel's speaker or microphone is in use. Try again in a moment.",
		panelMuted: "This panel's microphone is muted.",
		microphoneFailed: "De microfoon kon niet worden gebruikt. Controleer of er een microfoon is aangesloten en of deze browser die mag gebruiken.",
		nothingSent: "Er is niets verzonden. Houd de knop ingedrukt terwijl je spreekt.",
		startFailed: "Het omroepbericht kon niet worden gestart. Probeer het opnieuw.",
		connectionLost: "De verbinding met Home Assistant is verbroken. Probeer het opnieuw zodra de verbinding is hersteld.",
		limitReached: "De limiet van {seconds} seconden is bereikt.",
		noResult: "Er kwam geen reactie uit de kamers.",
		result: "{room}: {result}",
		resultPlayed: "Played",
		resultSent: "Verzonden",
		resultMuted: "Muted",
		resultOffline: "Offline",
		resultInterrupted: "Onderbroken",
		resultFailed: "Niet afgespeeld",
		shownAreas: "Areas on this card",
		shownAreasHelp: "Leave empty to show every area with a panel.",
		compact: "Compact",
		compactHelp: "When the card shows only one area, put it and the button on one line."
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
		noneShown: "The areas chosen for this card have no other panels.",
		roomsFailed: "Nie udało się wczytać pomieszczeń. Naciśnij przycisk, aby spróbować ponownie.",
		pickRoom: "Najpierw wybierz co najmniej jedno pomieszczenie.",
		idle: "Przytrzymaj, aby mówić",
		starting: "Uruchamianie…",
		live: "Mów teraz",
		finishing: "Kończenie…",
		needsHttps: "Mikrofon działa tylko wtedy, gdy Home Assistant jest otwarty przez HTTPS.",
		panelApp: "Wysyłanie komunikatów z tego panelu nie jest jeszcze dostępne.",
		panelBusy: "This panel's speaker or microphone is in use. Try again in a moment.",
		panelMuted: "This panel's microphone is muted.",
		microphoneFailed: "Nie udało się użyć mikrofonu. Sprawdź, czy mikrofon jest podłączony i czy ta przeglądarka ma do niego dostęp.",
		nothingSent: "Nic nie wysłano. Przytrzymuj przycisk przez cały czas mówienia.",
		startFailed: "Nie udało się rozpocząć nadawania. Spróbuj ponownie.",
		connectionLost: "Utracono połączenie z Home Assistant. Spróbuj ponownie po przywróceniu połączenia.",
		limitReached: "Osiągnięto limit czasu ({seconds} s).",
		noResult: "Nie otrzymano wyników z pomieszczeń.",
		result: "{room}: {result}",
		resultPlayed: "Played",
		resultSent: "Wysłano",
		resultMuted: "Muted",
		resultOffline: "Offline",
		resultInterrupted: "Przerwano",
		resultFailed: "Nie odtworzono",
		shownAreas: "Areas on this card",
		shownAreasHelp: "Leave empty to show every area with a panel.",
		compact: "Compact",
		compactHelp: "When the card shows only one area, put it and the button on one line."
	} },
	pt: { broadcast: {
		heading: "Panel Assistant Transmissão",
		description: "Mantenha um botão premido e fale para os painéis da sua casa.",
		rooms: "Divisões",
		panels: "{count} painéis",
		panelsOne: "{count} painel",
		noRooms: "Ainda não há painéis para os quais transmitir.",
		noneShown: "The areas chosen for this card have no other panels.",
		roomsFailed: "Não foi possível carregar as divisões. Prima o botão para tentar novamente.",
		pickRoom: "Escolha primeiro pelo menos uma divisão.",
		idle: "Mantenha premido para falar",
		starting: "A iniciar…",
		live: "Fale agora",
		finishing: "A terminar…",
		needsHttps: "O microfone só funciona se abrir o Home Assistant por HTTPS.",
		panelApp: "Ainda não é possível transmitir a partir deste painel.",
		panelBusy: "This panel's speaker or microphone is in use. Try again in a moment.",
		panelMuted: "This panel's microphone is muted.",
		microphoneFailed: "Não foi possível usar o microfone. Verifique se há um microfone ligado e se este navegador tem permissão para o usar.",
		nothingSent: "Nada foi enviado. Mantenha o botão premido enquanto fala.",
		startFailed: "Não foi possível iniciar a transmissão. Tente novamente.",
		connectionLost: "A ligação ao Home Assistant foi interrompida. Tente novamente quando a ligação for restabelecida.",
		limitReached: "Foi atingido o limite de {seconds} segundos.",
		noResult: "Nenhuma divisão devolveu um resultado.",
		result: "{room}: {result}",
		resultPlayed: "Played",
		resultSent: "Enviada",
		resultMuted: "Muted",
		resultOffline: "Offline",
		resultInterrupted: "Interrompida",
		resultFailed: "Não reproduzida",
		shownAreas: "Areas on this card",
		shownAreasHelp: "Leave empty to show every area with a panel.",
		compact: "Compact",
		compactHelp: "When the card shows only one area, put it and the button on one line."
	} },
	"pt-BR": { broadcast: {
		heading: "Panel Assistant Transmissão",
		description: "Pressione e segure um botão para falar com os painéis da sua casa.",
		rooms: "Cômodos",
		panels: "{count} painéis",
		panelsOne: "{count} painel",
		noRooms: "Ainda não há painéis para receber a transmissão.",
		noneShown: "The areas chosen for this card have no other panels.",
		roomsFailed: "Não foi possível carregar os cômodos. Pressione o botão para tentar novamente.",
		pickRoom: "Escolha pelo menos um cômodo primeiro.",
		idle: "Segure para falar",
		starting: "Iniciando…",
		live: "Fale agora",
		finishing: "Finalizando…",
		needsHttps: "O microfone só funciona se você abrir o Home Assistant via HTTPS.",
		panelApp: "Ainda não é possível transmitir deste painel.",
		panelBusy: "This panel's speaker or microphone is in use. Try again in a moment.",
		panelMuted: "This panel's microphone is muted.",
		microphoneFailed: "Não foi possível usar o microfone. Confira se há um microfone conectado e se este navegador tem permissão para usá-lo.",
		nothingSent: "Nada foi enviado. Mantenha o botão pressionado enquanto fala.",
		startFailed: "Não foi possível iniciar a transmissão. Tente novamente.",
		connectionLost: "A conexão com o Home Assistant foi perdida. Tente novamente quando a conexão voltar.",
		limitReached: "Foi atingido o limite de {seconds} segundos.",
		noResult: "Nenhum cômodo retornou um resultado.",
		result: "{room}: {result}",
		resultPlayed: "Played",
		resultSent: "Enviada",
		resultMuted: "Muted",
		resultOffline: "Offline",
		resultInterrupted: "Interrompida",
		resultFailed: "Não reproduzida",
		shownAreas: "Areas on this card",
		shownAreasHelp: "Leave empty to show every area with a panel.",
		compact: "Compact",
		compactHelp: "When the card shows only one area, put it and the button on one line."
	} },
	ro: { broadcast: {
		heading: "Panel Assistant Anunț",
		description: "Ține apăsat butonul și vorbește prin panourile din locuință.",
		rooms: "Camere",
		panels: "Panouri: {count}",
		"panels.few": "{count} panouri",
		panelsOne: "Panouri: {count}",
		noRooms: "Încă nu există panouri către care să trimiți anunțuri.",
		noneShown: "The areas chosen for this card have no other panels.",
		roomsFailed: "Camerele nu au putut fi încărcate. Apasă butonul pentru a încerca din nou.",
		pickRoom: "Alege mai întâi cel puțin o cameră.",
		idle: "Ține apăsat și vorbește",
		starting: "Se pornește…",
		live: "Vorbește acum",
		finishing: "Se finalizează…",
		needsHttps: "Microfonul funcționează doar dacă deschizi Home Assistant prin HTTPS.",
		panelApp: "Trimiterea de pe acest panou nu este încă disponibilă.",
		panelBusy: "This panel's speaker or microphone is in use. Try again in a moment.",
		panelMuted: "This panel's microphone is muted.",
		microphoneFailed: "Microfonul nu a putut fi folosit. Verifică dacă este conectat un microfon și dacă browserul are permisiunea de a-l folosi.",
		nothingSent: "Nu s-a trimis nimic. Ține butonul apăsat cât timp vorbești.",
		startFailed: "Anunțul nu a putut porni. Încearcă din nou.",
		connectionLost: "S-a pierdut conexiunea cu Home Assistant. Încearcă din nou când se restabilește.",
		limitReached: "S-a atins limita de timp ({seconds} s).",
		noResult: "Nu s-a primit niciun rezultat din camere.",
		result: "{room}: {result}",
		resultPlayed: "Played",
		resultSent: "Trimis",
		resultMuted: "Muted",
		resultOffline: "Offline",
		resultInterrupted: "Întrerupt",
		resultFailed: "Nu s-a redat",
		shownAreas: "Areas on this card",
		shownAreasHelp: "Leave empty to show every area with a panel.",
		compact: "Compact",
		compactHelp: "When the card shows only one area, put it and the button on one line."
	} },
	sv: { broadcast: {
		heading: "Panel Assistant Utrop",
		description: "Håll en knapp intryckt och tala till panelerna i ditt hem.",
		rooms: "Rum",
		panels: "{count} paneler",
		panelsOne: "{count} panel",
		noRooms: "Det finns inga paneler att göra utrop till ännu.",
		noneShown: "The areas chosen for this card have no other panels.",
		roomsFailed: "Det gick inte att läsa in rummen. Tryck på knappen för att försöka igen.",
		pickRoom: "Välj först minst ett rum.",
		idle: "Håll in för att tala",
		starting: "Startar…",
		live: "Tala nu",
		finishing: "Avslutar…",
		needsHttps: "Mikrofonen fungerar bara när Home Assistant öppnas via HTTPS.",
		panelApp: "Det går ännu inte att göra utrop från den här panelen.",
		panelBusy: "This panel's speaker or microphone is in use. Try again in a moment.",
		panelMuted: "This panel's microphone is muted.",
		microphoneFailed: "Det gick inte att använda mikrofonen. Kontrollera att en mikrofon är ansluten och att webbläsaren får använda den.",
		nothingSent: "Inget skickades. Håll knappen intryckt medan du talar.",
		startFailed: "Det gick inte att starta utropet. Försök igen.",
		connectionLost: "Anslutningen till Home Assistant bröts. Försök igen när den är tillbaka.",
		limitReached: "Tidsgränsen på {seconds} sekunder nåddes.",
		noResult: "Inga resultat kom tillbaka från rummen.",
		result: "{room}: {result}",
		resultPlayed: "Played",
		resultSent: "Skickat",
		resultMuted: "Muted",
		resultOffline: "Utan anslutning",
		resultInterrupted: "Avbrutet",
		resultFailed: "Spelades inte upp",
		shownAreas: "Areas on this card",
		shownAreasHelp: "Leave empty to show every area with a panel.",
		compact: "Compact",
		compactHelp: "When the card shows only one area, put it and the button on one line."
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
		noneShown: "The areas chosen for this card have no other panels.",
		roomsFailed: "Не вдалося завантажити кімнати. Натисніть кнопку, щоб спробувати ще раз.",
		pickRoom: "Спочатку виберіть хоча б одну кімнату.",
		idle: "Утримуйте, щоб говорити",
		starting: "Запуск…",
		live: "Говоріть зараз",
		finishing: "Завершення…",
		needsHttps: "Мікрофон працює, лише коли Home Assistant відкрито через HTTPS.",
		panelApp: "Надсилати оголошення з цієї панелі поки що неможливо.",
		panelBusy: "This panel's speaker or microphone is in use. Try again in a moment.",
		panelMuted: "This panel's microphone is muted.",
		microphoneFailed: "Не вдалося скористатися мікрофоном. Перевірте, чи під’єднано мікрофон і чи має цей браузер дозвіл на його використання.",
		nothingSent: "Нічого не надіслано. Утримуйте кнопку, поки говорите.",
		startFailed: "Не вдалося почати трансляцію. Спробуйте ще раз.",
		connectionLost: "Зв’язок із Home Assistant втрачено. Повторіть спробу, коли зв’язок відновиться.",
		limitReached: "Досягнуто обмеження часу ({seconds} с).",
		noResult: "З кімнат не надійшло жодного результату.",
		result: "{room}: {result}",
		resultPlayed: "Played",
		resultSent: "Надіслано",
		resultMuted: "Muted",
		resultOffline: "Поза мережею",
		resultInterrupted: "Перервано",
		resultFailed: "Не відтворено",
		shownAreas: "Areas on this card",
		shownAreasHelp: "Leave empty to show every area with a panel.",
		compact: "Compact",
		compactHelp: "When the card shows only one area, put it and the button on one line."
	} },
	"zh-Hans": { broadcast: {
		heading: "Panel Assistant 广播",
		description: "按住按钮说话，向家中的面板广播。",
		rooms: "房间",
		panels: "{count} 个面板",
		panelsOne: "{count} 个面板",
		noRooms: "目前没有可接收广播的面板。",
		noneShown: "The areas chosen for this card have no other panels.",
		roomsFailed: "无法加载房间列表。请按按钮重试。",
		pickRoom: "请先选择至少一个房间。",
		idle: "按住说话",
		starting: "正在启动…",
		live: "请说话",
		finishing: "正在结束…",
		needsHttps: "只有通过 HTTPS 打开 Home Assistant 才能使用麦克风。",
		panelApp: "暂时无法从此面板发送广播。",
		panelBusy: "This panel's speaker or microphone is in use. Try again in a moment.",
		panelMuted: "This panel's microphone is muted.",
		microphoneFailed: "无法使用麦克风。请检查是否已连接麦克风，并确认此浏览器有权使用它。",
		nothingSent: "未发送任何内容。说话时请一直按住按钮。",
		startFailed: "无法开始广播。请重试。",
		connectionLost: "与 Home Assistant 的连接已断开。请在连接恢复后重试。",
		limitReached: "已达到 {seconds} 秒的时限。",
		noResult: "未收到任何房间的播放结果。",
		result: "{room}：{result}",
		resultPlayed: "Played",
		resultSent: "已发送",
		resultMuted: "Muted",
		resultOffline: "离线",
		resultInterrupted: "已中断",
		resultFailed: "未播放",
		shownAreas: "Areas on this card",
		shownAreasHelp: "Leave empty to show every area with a panel.",
		compact: "Compact",
		compactHelp: "When the card shows only one area, put it and the button on one line."
	} },
	"zh-Hant": { broadcast: {
		heading: "Panel Assistant 廣播",
		description: "按住按鈕說話，向家中的面板廣播。",
		rooms: "房間",
		panels: "{count} 部面板",
		panelsOne: "{count} 部面板",
		noRooms: "目前沒有可接收廣播的面板。",
		noneShown: "The areas chosen for this card have no other panels.",
		roomsFailed: "無法載入房間清單。請按下按鈕重試。",
		pickRoom: "請先選取至少一個房間。",
		idle: "按住說話",
		starting: "正在啟動…",
		live: "請說話",
		finishing: "正在結束…",
		needsHttps: "只有透過 HTTPS 開啟 Home Assistant 才能使用麥克風。",
		panelApp: "目前無法從此面板傳送廣播。",
		panelBusy: "This panel's speaker or microphone is in use. Try again in a moment.",
		panelMuted: "This panel's microphone is muted.",
		microphoneFailed: "無法使用麥克風。請檢查是否已連接麥克風，並確認此瀏覽器有權使用它。",
		nothingSent: "未傳送任何內容。說話時請持續按住按鈕。",
		startFailed: "無法開始廣播。請重試。",
		connectionLost: "與 Home Assistant 的連線已中斷。請在連線恢復後重試。",
		limitReached: "已達 {seconds} 秒的時間限制。",
		noResult: "未收到任何房間的播放結果。",
		result: "{room}：{result}",
		resultPlayed: "Played",
		resultSent: "已傳送",
		resultMuted: "Muted",
		resultOffline: "離線",
		resultInterrupted: "已中斷",
		resultFailed: "未播放",
		shownAreas: "Areas on this card",
		shownAreasHelp: "Leave empty to show every area with a panel.",
		compact: "Compact",
		compactHelp: "When the card shows only one area, put it and the button on one line."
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
function m(e, t, n, r, i) {
	let a = /* @__PURE__ */ new Map();
	for (let t of e.children) t.rowKey !== void 0 && a.set(t.rowKey, t);
	let o = t.map((e) => {
		let t = n(e), o = r(e), s = a.get(t);
		return a.delete(t), s && s.rowSignature === o || (s = i(e, () => s.item), s.rowKey = t, s.rowSignature = o), s.item = e, s;
	}), s = new Set(o);
	for (let t of Array.from(e.children)) s.has(t) || e.removeChild(t);
	return o.forEach((t, n) => {
		e.children[n] !== t && e.insertBefore(t, e.children[n] ?? null);
	}), o;
}
// src/dom-build.mjs
function h(e, t, n) {
	let r = document.createElement(e);
	return t !== void 0 && (r.textContent = t), n && r.setAttribute("class", n), r;
}
// src/broadcast-audio.mjs
var g = 16e3;
g * .04;
function _(e, t) {
	let n = 0, r = 0, i = 0;
	return (a) => {
		let o = [];
		for (let s of a) {
			if (n += s, r += 1, i += t, i < e) continue;
			let a = Math.max(-32768, Math.min(32767, Math.round(n / r * 32768)));
			for (; i >= e; i -= e) o.push(a);
			n = 0, r = 0;
		}
		return Int16Array.from(o);
	};
}
function v(e = 640) {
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
function y(e, t = /* @__PURE__ */ new Int16Array()) {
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
var b = "<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"24 32 60 45\">\n<path d=\"M28,32 h52 a4,4 0 0 1 4,4 v37 a4,4 0 0 1 -4,4 h-52 a4,4 0 0 1 -4,-4 v-37 a4,4 0 0 1 4,-4 z\" fill=\"#607D8B\"/>\n<path d=\"M29,35 h50 a2,2 0 0 1 2,2 v35 a2,2 0 0 1 -2,2 h-50 a2,2 0 0 1 -2,-2 v-35 a2,2 0 0 1 2,-2 z\" fill=\"#10284A\" stroke=\"#CFD8DC\" stroke-width=\"1\"/>\n<g transform=\"translate(42.00,42.50) scale(0.1000)\">\n<path fill=\"#F2F4F9\" d=\"M240 224.813C240 233.063 233.25 239.813 225 239.813H15C6.75 239.813 0 233.063 0 224.813V134.813C0 126.563 4.77 115.043 10.61 109.203L109.39 10.423C115.22 4.59304 124.77 4.59304 130.6 10.423L229.39 109.213C235.22 115.043 240 126.573 240 134.823V224.823V224.813Z\"/>\n<path fill=\"#18BCF2\" d=\"M229.39 109.203L130.61 10.423C124.78 4.59304 115.23 4.59304 109.4 10.423L10.61 109.203C4.78 115.033 0 126.563 0 134.813V224.813C0 233.063 6.75 239.813 15 239.813H107.27L66.64 199.183C64.55 199.903 62.32 200.313 60 200.313C48.7 200.313 39.5 191.113 39.5 179.813C39.5 168.513 48.7 159.313 60 159.313C71.3 159.313 80.5 168.513 80.5 179.813C80.5 182.143 80.09 184.373 79.37 186.463L111 218.093V102.213C104.2 98.873 99.5 91.893 99.5 83.823C99.5 72.523 108.7 63.323 120 63.323C131.3 63.323 140.5 72.523 140.5 83.823C140.5 91.893 135.8 98.873 129 102.213V183.483L160.46 152.023C159.84 150.063 159.5 147.983 159.5 145.823C159.5 134.523 168.7 125.323 180 125.323C191.3 125.323 200.5 134.523 200.5 145.823C200.5 157.123 191.3 166.323 180 166.323C177.5 166.323 175.12 165.853 172.91 165.033L129 208.943V239.823H225C233.25 239.823 240 233.073 240 224.823V134.823C240 126.573 235.23 115.053 229.39 109.213V109.203Z\"/>\n</g>\n</svg>\n", x = "panel-assistant-broadcast", S = [
	"__panelAssistantWebView",
	"__panelMicrophone",
	"__panelMicrophoneState",
	"__panelNotifications",
	"__panelNotificationAdmission",
	"haPaneldV2"
], C = 3 * g / 640, w = 15e3, T = {
	heard: "resultPlayed",
	played: "resultSent",
	muted: "resultMuted",
	offline: "resultOffline",
	interrupted: "resultInterrupted",
	failed: "resultFailed"
}, E = 1e4, D = {
	busy: "panelBusy",
	muted: "panelMuted",
	touch: "nothingSent"
}, O = /* @__PURE__ */ new Set(["heard", "played"]), k = (e) => `url('data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">${e}</svg>`)}')`, A = k("<rect x=\"9\" y=\"2.5\" width=\"6\" height=\"11.5\" rx=\"3\" /><path d=\"M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3.5\" fill=\"none\" stroke=\"#000\" stroke-width=\"2\" stroke-linecap=\"round\"/>"), j = k("<path d=\"M5 12.5l4.5 4.5L19 7\" fill=\"none\" stroke=\"#000\" stroke-width=\"2.6\" stroke-linecap=\"round\" stroke-linejoin=\"round\"/>"), M = `<style>
  :host{--line:var(--divider-color,rgba(127,127,127,.4));--fill:var(--primary-color);--live:var(--error-color)}
  @supports (color:color-mix(in srgb,red 10%,blue)){:host{--fill:color-mix(in srgb,var(--primary-color) 80%,#000);--live:color-mix(in srgb,var(--error-color) 88%,#000)}}
  .head{display:flex;align-items:center;gap:10px;padding:14px 16px 0;color:var(--primary-text-color)}
  .mark{flex:none;width:32px}
  .mark svg{display:block;width:100%;height:auto}
  #title{font-size:var(--ha-font-size-l,16px);font-weight:var(--ha-font-weight-medium,500);line-height:1.3;overflow-wrap:anywhere}
  .box{padding:10px 16px 16px;color:var(--primary-text-color)}
  button{font:inherit;cursor:pointer}
  button:disabled{opacity:.5;cursor:default}
  button:focus-visible{outline:2px solid var(--primary-text-color);outline-offset:2px}
  #areas{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(140px,100%),1fr));gap:8px;margin-bottom:12px}
  #areas:empty{display:none}
  #areas button{display:flex;align-items:center;gap:10px;min-width:0;min-height:52px;padding:6px 10px;border-radius:12px;background:none;border:1px solid var(--line);color:var(--secondary-text-color);line-height:1.3;text-align:start}
  #areas button[aria-pressed=true]{border-color:var(--primary-color);color:var(--primary-text-color)}
  @supports (color:color-mix(in srgb,red 10%,blue)){#areas button[aria-pressed=true]{background:color-mix(in srgb,var(--primary-color) 14%,transparent)}}
  #areas button[aria-pressed=true]:disabled{opacity:1}
  #areas button[aria-pressed=false]:disabled{border-style:dashed;opacity:.7}
  .tick{flex:none;display:grid;place-items:center;box-sizing:border-box;width:22px;height:22px;border:2px solid var(--line);border-radius:50%}
  [aria-pressed=true] .tick{background:var(--fill);border-color:var(--fill)}
  [aria-pressed=true] .tick::before{content:"";width:14px;height:14px;background:var(--text-primary-color,#fff);-webkit-mask:${j} center/contain no-repeat;mask:${j} center/contain no-repeat}
  .words{min-width:0;overflow-wrap:anywhere}
  .words span,.words small{display:block}
  .words small{font-size:12px;color:var(--secondary-text-color)}
  .words .result{font-weight:600;color:var(--primary-text-color)}
  .words .dot::before{content:"";display:inline-block;width:7px;height:7px;margin-inline-end:5px;border-radius:50%;background:var(--warning-color)}
  .words .dot.lost::before{background:var(--error-color)}
  #talk{display:flex;align-items:center;justify-content:center;gap:8px;width:100%;min-height:52px;padding:0 20px;border:0;border-radius:999px;background:var(--fill);color:var(--text-primary-color,#fff);font-size:16px;font-weight:500;transition:background-color .15s;touch-action:none;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none;-webkit-tap-highlight-color:transparent}
  #talk::before{content:"";flex:none;width:24px;height:24px;background:currentColor;-webkit-mask:${A} center/contain no-repeat;mask:${A} center/contain no-repeat}
  #talk.starting,#talk.finishing{opacity:.7}
  #talk.live{background:var(--live);animation:ring 1.3s ease-out infinite}
  @keyframes ring{from{box-shadow:0 0 0 0 var(--live)}to{box-shadow:0 0 0 10px transparent}}
  .compact{display:flex;align-items:center;padding:12px 16px}
  .compact .head{padding:0}
  .compact #title,.compact .tick{display:none}
  .compact .box{flex:1;display:flex;flex-wrap:wrap;align-items:center;gap:0 12px;min-width:0;padding:0 0 0 12px}
  .compact #areas{flex:1 1 90px;display:block;margin:0}
  .compact #areas button{min-height:0;padding:0;border:0;background:none;cursor:default}
  .compact #talk{flex:0 1 auto;width:auto;min-width:156px}
  .compact #status:not(.spoken){flex-basis:100%;margin-top:8px}
  @media (prefers-reduced-motion:reduce){#talk.live{animation:none}}
  #status{margin:12px 0 0;text-align:center;color:var(--secondary-text-color)}
  #status:empty{display:none}
  .spoken{position:absolute;width:1px;height:1px;margin:0!important;padding:0;overflow:hidden;clip-path:inset(50%)}
</style>
<ha-card id="card">
  <div class="head"><span class="mark" aria-hidden="true">${b}</span><span id="title"></span></div>
  <div class="box">
    <div id="areas" role="group"></div>
    <button id="talk" type="button"></button>
    <p id="status" aria-live="polite"></p><ul id="results" class="spoken" aria-live="polite"></ul>
  </div>
</ha-card>`, N = () => S.some((e) => e in window), P = (e) => window.haPaneldV2?.postMessage(JSON.stringify({ type: e })), F = () => window.isSecureContext && !!navigator.mediaDevices?.getUserMedia, I = null;
function L(e) {
	I === e && (I = null, e.asked && P("broadcastStop")), e.processor && (e.processor.onaudioprocess = null, e.processor.disconnect());
	for (let t of e.stream?.getTracks() ?? []) t.stop();
	e.context?.close().catch(() => {}), e.processor = e.stream = e.context = null;
}
var R = class extends HTMLElement {
	#e;
	#t;
	#n = [];
	#r = !1;
	#i;
	#a = c("broadcast", "en");
	#o = null;
	#s = !1;
	#c = null;
	#l = null;
	#u = /* @__PURE__ */ new Map();
	#d = /* @__PURE__ */ new Set();
	#f = null;
	#p = null;
	#m = /* @__PURE__ */ new Map();
	#h = !1;
	#g = (e) => this.shadowRoot.querySelector(`#${e}`);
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
				}
			],
			computeLabel: ({ name: t }) => ({
				areas: e.shownAreas,
				compact: e.compact
			})[t],
			computeHelper: ({ name: t }) => ({
				areas: e.shownAreasHelp,
				compact: e.compactHelp
			})[t]
		};
	}
	constructor() {
		super(), this.attachShadow({ mode: "open" }), this.shadowRoot.innerHTML = M;
		let e = this.#g("talk");
		e.addEventListener("pointerdown", (t) => {
			t.button === 0 && (t.preventDefault(), e.setPointerCapture(t.pointerId), this.#A(t.pointerId));
		});
		for (let t of [
			"pointerup",
			"pointercancel",
			"lostpointercapture",
			"blur"
		]) e.addEventListener(t, this.#L);
		e.addEventListener("keydown", (e) => {
			(e.key === " " || e.key === "Enter") && (e.preventDefault(), e.repeat || this.#A());
		}), e.addEventListener("pointermove", (e) => {
			e.pointerType !== "touch" && !(e.buttons & 1) && this.#f && e.pointerId === this.#f.pointer && this.#L();
		}), e.addEventListener("keyup", this.#L), e.addEventListener("contextmenu", (e) => e.preventDefault());
	}
	setConfig(e) {
		this.#t = typeof e?.title == "string" ? e.title : void 0, this.#n = Array.isArray(e?.areas) ? e.areas : [], this.#r = e?.compact === !0, this.#B();
	}
	getCardSize() {
		return this.#O() ? 2 : 5;
	}
	set hass(e) {
		let t = e.devices !== this.#e?.devices || e.areas !== this.#e?.areas;
		this.#e = e, t && (this.#C(), this.#B());
		let n = e.locale?.language ?? e.language;
		n !== this.#i && (this.#i = n, this.#a = c("broadcast", n), this.#B()), this.#_();
	}
	connectedCallback() {
		this.#_();
	}
	disconnectedCallback() {
		this.#L(), this.#h && this.#v("removeEventListener"), this.#h = !1, clearTimeout(this.#l);
	}
	#_() {
		this.#h || !this.#e || !this.isConnected || (this.#h = !0, this.#v("addEventListener"), this.#x(), P("broadcastQuery"));
	}
	#v(e) {
		window.haPaneldV2?.[e]("message", this.#j), this.#e.connection[e]("ready", this.#x), this.#e.connection[e]("disconnected", this.#b), document[e]("visibilitychange", this.#y);
		for (let t of ["pagehide", "blur"]) window[e](t, this.#L);
	}
	#y = () => {
		document.visibilityState === "hidden" ? this.#L() : (P("broadcastQuery"), this.#f || this.#x());
	};
	#b = () => {
		this.#f && this.#R(["connectionLost"]);
	};
	#x = async () => {
		try {
			this.#o = await this.#e.callWS({ type: "panel_assistant/broadcast/rooms" }), this.#s = !1;
		} catch {
			this.#s = !0;
		}
		this.#p?.[0] === "pickRoom" && this.#S()?.some((e) => this.#k(e)) && (this.#p = null), this.#B();
	};
	#S() {
		return this.#o?.filter((e) => e.id !== this.#c && (!this.#n.length || this.#n.includes(this.#u.get(e.id)?.area_id)));
	}
	#C() {
		this.#u.clear();
		for (let { identifiers: e, area_id: t } of Object.values(this.#e.devices ?? {})) {
			let n = this.#e.areas?.[t];
			if (n) for (let [t, r] of e) t === "panel_assistant" && this.#u.set(r, n);
		}
	}
	#w(e) {
		return this.#u.has(e.id) ? `area:${this.#u.get(e.id).area_id}` : e.id;
	}
	#T() {
		let e = /* @__PURE__ */ new Map();
		for (let t of this.#S() ?? []) {
			let n = this.#w(t);
			e.has(n) || e.set(n, {
				key: n,
				name: this.#u.get(t.id)?.name ?? t.name,
				rooms: []
			}), e.get(n).rooms.push(t);
		}
		return [...e.values()].sort((e, t) => e.name.localeCompare(t.name));
	}
	#E({ key: e, rooms: t }) {
		let n = this.#a, r = this.#m.get(e), i = r?.size === t.length && t.every((e) => r.has(e.id)), a = t.map((e) => ({
			room: e,
			result: i ? r.get(e.id) : e.available ? null : "offline"
		})).filter(({ result: e }) => e), o = a.filter(({ result: e }) => !O.has(e)), s = (e) => n[T[e]];
		return {
			ended: i,
			text: o.length ? o.length === t.length && o.every(({ result: e }) => e === o[0].result) ? s(o[0].result) : o.map(({ room: e, result: t }) => u(n.result, {
				room: e.name,
				result: s(t)
			})).join(", ") : i ? s(a.some(({ result: e }) => e === "played") ? "played" : "heard") : l(n, "panels", "panels", t.length, { count: t.length }),
			look: i ? `result${o.length ? " dot" : ""}${o.some(({ result: e }) => e !== "muted") ? " lost" : ""}` : null
		};
	}
	#D() {
		return N() ? !!this.#c : F();
	}
	#O() {
		return this.#r && this.#T().length === 1;
	}
	#k(e) {
		return e.available && (this.#O() || !this.#d.has(this.#w(e)));
	}
	#A(e = null) {
		if (this.#f || I || !this.#e || !this.#D()) return;
		let t = this.#S();
		if (!t?.length) {
			this.#x();
			return;
		}
		let n = t.filter((e) => this.#k(e)), { connection: r } = this.#e;
		if (this.#m.clear(), this.#p = n.length ? r.connected === !1 ? ["connectionLost"] : null : ["pickRoom"], this.#p) n.length || this.#x();
		else {
			let t = this.#T().filter((e) => e.rooms.some((e) => n.includes(e)));
			this.#f = {
				phase: "starting",
				pointer: e,
				rooms: n,
				groups: t,
				connection: r,
				source: this.#c,
				pending: [],
				framer: v(),
				frames: 0,
				maxSeconds: 60
			}, this.#f.source ? (I = this.#f, this.#N(this.#f)) : (this.#f.context = new AudioContext(), this.#f.context.resume().catch(() => {}), this.#M(this.#f));
		}
		this.#B();
	}
	#j = ({ data: e }) => {
		let t = JSON.parse(e), n = this.#f;
		if (t.type === "broadcastState") this.#c = t.room, clearTimeout(this.#l), !t.room && this.#h && (this.#l = setTimeout(() => P("broadcastQuery"), E)), this.#B();
		else if (!n?.asked) return;
		else if (t.type === "broadcastTalk" && n.phase === "starting") {
			if (t.ok) {
				n.phase = "live", this.#B();
				return;
			}
			I = null, this.#R([D[t.reason] ?? "startFailed"]);
		} else t.type === "broadcastEnded" && n.phase === "live" && (I = null, this.#L());
	};
	async #M(e) {
		try {
			if (e.stream = await navigator.mediaDevices.getUserMedia({ audio: {
				channelCount: 1,
				echoCancellation: !0,
				noiseSuppression: !0,
				autoGainControl: !0
			} }), this.#f !== e) {
				L(e);
				return;
			}
			let { context: t } = e, n = _(t.sampleRate, g), r = e.processor = t.createScriptProcessor(4096, 1, 1), i = t.createGain();
			i.gain.value = 0, r.onaudioprocess = (t) => this.#P(e, n(t.inputBuffer.getChannelData(0))), t.createMediaStreamSource(e.stream).connect(r), r.connect(i), i.connect(t.destination);
		} catch {
			this.#f === e && this.#R(["microphoneFailed"]);
		}
	}
	#N(e) {
		e.subscription = e.connection.subscribeMessage((t) => this.#I(e, t), {
			type: "panel_assistant/broadcast/start",
			rooms: e.rooms.map((e) => e.id),
			...e.source && { source: e.source }
		}, { resubscribe: !1 }), e.subscription.catch((t) => {
			this.#f === e && this.#R([D[t?.code] ?? "startFailed"]);
		});
	}
	#P(e, t) {
		e.phase === "starting" && (e.phase = "live", this.#N(e), this.#B());
		let n = e.framer.push(t);
		e.frames += n.length, e.pending.push(...n), this.#F(e), e.pending.length > C && e.pending.splice(0, e.pending.length - C), e.frames * 640 >= e.maxSeconds * 16e3 && (this.#p = ["limitReached", { seconds: e.maxSeconds }], this.#L());
	}
	#F(e) {
		if (e.handler === void 0) return;
		let { socket: t } = e.connection;
		for (let n of e.pending.splice(0)) t.send(y(e.handler, n));
		e.phase === "finishing" && t.send(y(e.handler));
	}
	#I(e, t) {
		if (this.#f === e) {
			if (t.kind === "ready") e.handler = t.handler, e.maxSeconds = t.max_seconds, e.source && (e.asked = !0, P("broadcastTalk")), this.#F(e);
			else if (t.kind === "end") {
				let n = (n) => e.rooms.includes(n) ? t.heard?.includes(n.id) ? "heard" : T[t.rooms[n.id]] ? t.rooms[n.id] : "failed" : "offline";
				for (let { key: t, rooms: r } of e.groups) this.#m.set(t, new Map(r.map((e) => [e.id, n(e)])));
				this.#R(this.#p);
			}
		}
	}
	#L = () => {
		let e = this.#f;
		e && e.phase !== "finishing" && (e.phase === "starting" ? this.#R(["nothingSent"]) : (e.phase = "finishing", L(e), e.pending.push(...e.framer.flush()), e.timer = setTimeout(() => this.#R(["noResult"]), w), this.#F(e), this.#B()));
	};
	#R(e) {
		let t = this.#f;
		this.#f = null, this.#p = e, clearTimeout(t.timer), L(t), t.subscription?.then((e) => e()).catch(() => {}), this.#B(), this.#x();
	}
	#z() {
		let e = this.#a;
		if (!this.#f) {
			if (!this.#D()) return N() ? e.panelApp : e.needsHttps;
			if (!this.#p && !this.#o && this.#s) return e.roomsFailed;
			if (!this.#p && this.#S()?.length === 0) return this.#n.length && this.#o.length ? e.noneShown : e.noRooms;
		}
		return this.#p ? u(e[this.#p[0]], this.#p[1] ?? {}) : "";
	}
	#B() {
		let e = this.#a;
		d(this.#g("title"), this.#t ?? e.heading), f(this.#g("areas"), "aria-label", e.rooms);
		let t = this.#T(), n = this.#O();
		f(this.#g("card"), "class", n ? "compact" : null);
		let r = m(this.#g("areas"), t, (e) => e.key, (e) => e.name, (e, t) => {
			let n = h("button");
			return n.setAttribute("type", "button"), n.words = h("span", void 0, "words"), n.line = h("small"), n.words.append(h("span", e.name), n.line), n.append(h("span", void 0, "tick"), n.words), n.addEventListener("click", () => {
				let { key: e, rooms: n } = t();
				this.#f || this.#O() || !n.some((e) => e.available) || (this.#d.delete(e) || this.#d.add(e), this.#p = null, this.#m.clear(), this.#B());
			}), n;
		}), i = this.#f?.rooms;
		for (let e of r) {
			let { rooms: t } = e.item, { text: r, look: a } = this.#E(e.item);
			d(e.line, r), f(e.line, "class", a), f(e, "aria-pressed", String(t.some((e) => i ? i.some(({ id: t }) => t === e.id) : this.#k(e)))), p(e, n || !!i || !t.some((e) => e.available));
		}
		let a = this.#g("talk"), o = this.#f?.phase;
		d(a, e[o ?? "idle"]), f(a, "class", o), p(a, !this.#D());
		let s = this.#z();
		d(this.#g("status"), s || e[o]), f(this.#g("status"), "class", !s && o ? "spoken" : null);
		let c = t.map((e) => ({
			name: e.name,
			key: e.key,
			...this.#E(e)
		})).filter((e) => e.ended);
		m(this.#g("results"), c, (e) => e.key, (e) => `${e.name}: ${e.text}`, (t) => h("li", u(e.result, {
			room: t.name,
			result: t.text
		})));
	}
};
if (customElements.whenDefined("home-assistant").then(() => {
	customElements.get(x) || customElements.define(x, R);
}), window.customCards ??= [], !window.customCards.some((e) => e.type === x)) {
	let { heading: e, description: t } = c("broadcast", document.documentElement?.lang);
	window.customCards.push({
		type: x,
		name: e,
		description: t,
		preview: !0
	});
}
export { S as PANEL_APP_GLOBALS };
