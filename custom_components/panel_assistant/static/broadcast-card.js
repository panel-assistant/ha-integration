// src/translations/index.mjs
var e = Object.freeze({
	en: { broadcast: {
		heading: "Broadcast",
		description: "Hold a button and speak to the panels in your home.",
		rooms: "Rooms",
		roomOffline: "{room} (offline)",
		noRooms: "There are no panels to broadcast to yet.",
		roomsFailed: "The rooms could not be loaded. Press the button to try again.",
		pickRoom: "Choose at least one room first.",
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
		noResult: "No result came back from the rooms.",
		result: "{room}: {result}",
		resultPlayed: "Played",
		resultSent: "Sent",
		resultMuted: "Muted",
		resultOffline: "Offline",
		resultInterrupted: "Interrupted",
		resultFailed: "Did not play"
	} },
	cs: { broadcast: {
		heading: "Hlášení",
		description: "Podržte tlačítko a promluvte k lidem u panelů ve vaší domácnosti.",
		rooms: "Místnosti",
		roomOffline: "{room} (offline)",
		noRooms: "Zatím nejsou k dispozici žádné panely pro hlášení.",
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
		resultFailed: "Nepřehrálo se"
	} },
	da: { broadcast: {
		heading: "Fællesbesked",
		description: "Hold en knap nede, og tal til panelerne i dit hjem.",
		rooms: "Rum",
		roomOffline: "{room} (offline)",
		noRooms: "Der er endnu ingen paneler at sende fællesbeskeder til.",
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
		resultFailed: "Ikke afspillet"
	} },
	de: { broadcast: {
		heading: "Durchsage",
		description: "Halte eine Taste gedrückt und sprich über die Panels in deinem Zuhause.",
		rooms: "Räume",
		roomOffline: "{room} (offline)",
		noRooms: "Es gibt noch keine Panels für Durchsagen.",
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
		resultFailed: "Nicht abgespielt"
	} },
	es: { broadcast: {
		heading: "Anuncio",
		description: "Mantén pulsado un botón y habla a través de los paneles de tu casa.",
		rooms: "Habitaciones",
		roomOffline: "{room} (sin conexión)",
		noRooms: "Aún no hay paneles a los que enviar anuncios.",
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
		resultFailed: "No se reprodujo"
	} },
	fi: { broadcast: {
		heading: "Kuulutus",
		description: "Pidä painiketta painettuna ja kuuluta kotisi paneelien kautta.",
		rooms: "Huoneet",
		roomOffline: "{room} (ei yhteyttä)",
		noRooms: "Kuulutusta ei voi vielä lähettää yhdellekään paneelille.",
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
		resultFailed: "Ei toistettu"
	} },
	fr: { broadcast: {
		heading: "Annonce",
		description: "Maintenez le bouton enfoncé pour parler via les panneaux de votre domicile.",
		rooms: "Pièces",
		roomOffline: "{room} (hors ligne)",
		noRooms: "Aucun panneau ne peut encore recevoir d’annonce.",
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
		resultFailed: "Lecture impossible"
	} },
	hu: { broadcast: {
		heading: "Bemondás",
		description: "Tartsa nyomva a gombot, és beszéljen az otthonában lévő paneleken keresztül.",
		rooms: "Helyiségek",
		roomOffline: "{room} (offline)",
		noRooms: "Még nincs olyan panel, amelyre bemondást küldhetne.",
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
		resultFailed: "Nem sikerült lejátszani"
	} },
	it: { broadcast: {
		heading: "Annuncio",
		description: "Tieni premuto un pulsante e parla attraverso i pannelli di casa.",
		rooms: "Stanze",
		roomOffline: "{room} (offline)",
		noRooms: "Non ci sono ancora pannelli a cui inviare annunci.",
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
		resultFailed: "Non riprodotto"
	} },
	nb: { broadcast: {
		heading: "Fellesmelding",
		description: "Hold inne en knapp og snakk til panelene i hjemmet ditt.",
		rooms: "Rom",
		roomOffline: "{room} (frakoblet)",
		noRooms: "Det er ingen paneler å sende fellesmeldinger til ennå.",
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
		resultFailed: "Ikke avspilt"
	} },
	nl: { broadcast: {
		heading: "Omroepbericht",
		description: "Houd een knop ingedrukt en spreek via de panelen in je huis.",
		rooms: "Kamers",
		roomOffline: "{room} (offline)",
		noRooms: "Er zijn nog geen panelen om een omroepbericht naar te sturen.",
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
		resultFailed: "Niet afgespeeld"
	} },
	pl: { broadcast: {
		heading: "Komunikat głosowy",
		description: "Przytrzymaj przycisk i mów do paneli w domu.",
		rooms: "Pomieszczenia",
		roomOffline: "{room} (offline)",
		noRooms: "Nie ma jeszcze paneli, do których można wysłać komunikat.",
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
		resultFailed: "Nie odtworzono"
	} },
	pt: { broadcast: {
		heading: "Transmissão",
		description: "Mantenha um botão premido e fale para os painéis da sua casa.",
		rooms: "Divisões",
		roomOffline: "{room} (offline)",
		noRooms: "Ainda não há painéis para os quais transmitir.",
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
		resultFailed: "Não reproduzida"
	} },
	"pt-BR": { broadcast: {
		heading: "Transmissão",
		description: "Pressione e segure um botão para falar com os painéis da sua casa.",
		rooms: "Cômodos",
		roomOffline: "{room} (offline)",
		noRooms: "Ainda não há painéis para receber a transmissão.",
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
		resultFailed: "Não reproduzida"
	} },
	ro: { broadcast: {
		heading: "Anunț",
		description: "Ține apăsat butonul și vorbește prin panourile din locuință.",
		rooms: "Camere",
		roomOffline: "{room} (offline)",
		noRooms: "Încă nu există panouri către care să trimiți anunțuri.",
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
		resultFailed: "Nu s-a redat"
	} },
	sv: { broadcast: {
		heading: "Utrop",
		description: "Håll en knapp intryckt och tala till panelerna i ditt hem.",
		rooms: "Rum",
		roomOffline: "{room} (utan anslutning)",
		noRooms: "Det finns inga paneler att göra utrop till ännu.",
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
		resultFailed: "Spelades inte upp"
	} },
	uk: { broadcast: {
		heading: "Голосове оголошення",
		description: "Утримуйте кнопку й говоріть до панелей у вашому домі.",
		rooms: "Кімнати",
		roomOffline: "{room} (поза мережею)",
		noRooms: "Ще немає панелей, на які можна надіслати оголошення.",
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
		resultFailed: "Не відтворено"
	} },
	"zh-Hans": { broadcast: {
		heading: "广播",
		description: "按住按钮说话，向家中的面板广播。",
		rooms: "房间",
		roomOffline: "{room}（离线）",
		noRooms: "目前没有可接收广播的面板。",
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
		resultFailed: "未播放"
	} },
	"zh-Hant": { broadcast: {
		heading: "廣播",
		description: "按住按鈕說話，向家中的面板廣播。",
		rooms: "房間",
		roomOffline: "{room}（離線）",
		noRooms: "目前沒有可接收廣播的面板。",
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
		resultFailed: "未播放"
	} }
}), t = e.en, n = Object.keys(e);
function r(e) {
	if (typeof e != "string") return "en";
	let t = e.trim().replaceAll("_", "-").toLowerCase(), r = t.split("-")[0];
	return r === "pt" ? /^pt-br(?:-|$)/.test(t) ? "pt-BR" : t === "pt" || /^pt-pt(?:-|$)/.test(t) ? "pt" : "en" : r === "zh" ? /^zh-hans(?:-|$)/.test(t) ? "zh-Hans" : /^zh-(?:hant|tw|hk|mo)(?:-|$)/.test(t) ? "zh-Hant" : t === "zh" || /^zh-(?:cn|sg)(?:-|$)/.test(t) ? "zh-Hans" : "en" : t === "no" || /^no-no(?:-|$)/.test(t) ? "nb" : n.includes(r) ? r : "en";
}
var i = /* @__PURE__ */ new WeakMap();
function a(e) {
	return [...e.matchAll(/\{([A-Za-z_]+)\}/g)].map((e) => e[1]).sort().join(",");
}
function o(n, o, s = e) {
	let c = t[n], l = r(o), u = s[l]?.[n], d = {}, f = {};
	for (let [e, t] of Object.entries(c)) {
		let n = u?.[e], r = typeof n == "string" && (n || !t) && a(n) === a(t);
		r && (d[e] = n), (r || !e.includes(".")) && (f[e] = r ? n : t);
	}
	return i.set(f, {
		english: c,
		locale: l,
		available: d
	}), f;
}
function s(e, t) {
	return e.replace(/\{([A-Za-z_]+)\}/g, (e, n) => Object.hasOwn(t, n) ? String(t[n]) : e);
}
// src/dom-update.mjs
function c(e, t) {
	let n = String(t ?? "");
	e.textContent !== n && (e.textContent = n);
}
function l(e, t, n) {
	n == null || n === !1 ? e.getAttribute(t) !== null && e.removeAttribute(t) : e.getAttribute(t) !== String(n) && e.setAttribute(t, String(n));
}
function u(e, t) {
	e.hidden !== !!t && (e.hidden = !!t);
}
function d(e, t) {
	e.disabled !== !!t && (e.disabled = !!t);
}
function f(e, t, n, r, i) {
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
function p(e, t, n) {
	let r = document.createElement(e);
	return t !== void 0 && (r.textContent = t), n && r.setAttribute("class", n), r;
}
// src/broadcast-audio.mjs
var m = 16e3;
m * .04;
function h(e, t) {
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
function g(e = 640) {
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
function _(e, t = /* @__PURE__ */ new Int16Array()) {
	let n = new Uint8Array(1 + t.length * 2);
	n[0] = e;
	let r = new DataView(n.buffer);
	return t.forEach((e, t) => r.setInt16(1 + t * 2, e, !0)), n;
}
// src/broadcast-look.mjs
var v = "<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"24 32 60 45\">\n<path d=\"M28,32 h52 a4,4 0 0 1 4,4 v37 a4,4 0 0 1 -4,4 h-52 a4,4 0 0 1 -4,-4 v-37 a4,4 0 0 1 4,-4 z\" fill=\"#607D8B\"/>\n<path d=\"M29,35 h50 a2,2 0 0 1 2,2 v35 a2,2 0 0 1 -2,2 h-50 a2,2 0 0 1 -2,-2 v-35 a2,2 0 0 1 2,-2 z\" fill=\"#10284A\" stroke=\"#CFD8DC\" stroke-width=\"1\"/>\n<g transform=\"translate(42.00,42.50) scale(0.1000)\">\n<path fill=\"#F2F4F9\" d=\"M240 224.813C240 233.063 233.25 239.813 225 239.813H15C6.75 239.813 0 233.063 0 224.813V134.813C0 126.563 4.77 115.043 10.61 109.203L109.39 10.423C115.22 4.59304 124.77 4.59304 130.6 10.423L229.39 109.213C235.22 115.043 240 126.573 240 134.823V224.823V224.813Z\"/>\n<path fill=\"#18BCF2\" d=\"M229.39 109.203L130.61 10.423C124.78 4.59304 115.23 4.59304 109.4 10.423L10.61 109.203C4.78 115.033 0 126.563 0 134.813V224.813C0 233.063 6.75 239.813 15 239.813H107.27L66.64 199.183C64.55 199.903 62.32 200.313 60 200.313C48.7 200.313 39.5 191.113 39.5 179.813C39.5 168.513 48.7 159.313 60 159.313C71.3 159.313 80.5 168.513 80.5 179.813C80.5 182.143 80.09 184.373 79.37 186.463L111 218.093V102.213C104.2 98.873 99.5 91.893 99.5 83.823C99.5 72.523 108.7 63.323 120 63.323C131.3 63.323 140.5 72.523 140.5 83.823C140.5 91.893 135.8 98.873 129 102.213V183.483L160.46 152.023C159.84 150.063 159.5 147.983 159.5 145.823C159.5 134.523 168.7 125.323 180 125.323C191.3 125.323 200.5 134.523 200.5 145.823C200.5 157.123 191.3 166.323 180 166.323C177.5 166.323 175.12 165.853 172.91 165.033L129 208.943V239.823H225C233.25 239.823 240 233.073 240 224.823V134.823C240 126.573 235.23 115.053 229.39 109.213V109.203Z\"/>\n</g>\n</svg>", y = ".pill,.notice-pill{display:inline-flex;align-items:center;gap:6px;flex:0 0 auto;white-space:nowrap;padding:0 10px;line-height:1.3;border-radius:999px;border:1px solid var(--border-strong);font-size:.82rem;font-weight:600;vertical-align:middle}.pill.dot::before,.notice-pill::before{content:\"\";width:7px;height:7px;border-radius:50%;background:var(--accent)}", b = "panel-assistant-broadcast", x = [
	"__panelAssistantWebView",
	"__panelMicrophone",
	"__panelMicrophoneState",
	"__panelNotifications",
	"__panelNotificationAdmission",
	"haPaneldV2"
], S = 3 * m / 640, C = 15e3, w = {
	heard: "resultPlayed",
	played: "resultSent",
	muted: "resultMuted",
	offline: "resultOffline",
	interrupted: "resultInterrupted",
	failed: "resultFailed"
}, T = 1e4, E = {
	busy: "panelBusy",
	muted: "panelMuted",
	touch: "nothingSent"
}, D = /* @__PURE__ */ new Set(["heard", "played"]), O = (e) => `url('data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">${e}</svg>`)}')`, k = O("<rect x=\"9\" y=\"2.5\" width=\"6\" height=\"11.5\" rx=\"3\" fill=\"#fff\"/><path d=\"M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3.5\" fill=\"none\" stroke=\"#fff\" stroke-width=\"2\" stroke-linecap=\"round\"/>"), A = O("<path d=\"M5 12.5l4.5 4.5L19 7\" fill=\"none\" stroke=\"#000\" stroke-width=\"2.6\" stroke-linecap=\"round\" stroke-linejoin=\"round\"/>"), j = `<style>
  :host{--border-strong:var(--divider-color,rgba(127,127,127,.4));--accent:var(--warning-color,#d9a528)}
  ${y}
  .head{display:flex;align-items:center;gap:10px;padding:14px 16px 0;color:var(--primary-text-color)}
  .mark{flex:none;width:32px}
  .mark svg{display:block;width:100%;height:auto}
  #title{font-size:var(--ha-font-size-l,16px);font-weight:var(--ha-font-weight-medium,500);line-height:1.3;overflow-wrap:anywhere}
  .box{padding:14px 16px 18px;color:var(--primary-text-color)}
  .cap{font-size:11px;letter-spacing:.06em;text-transform:uppercase;color:var(--secondary-text-color)}
  button{font:inherit;cursor:pointer}
  button:disabled{opacity:.5;cursor:default}
  #rooms{display:flex;flex-wrap:wrap;gap:8px;margin:6px 0 18px}
  #rooms:empty{display:none}
  #rooms button{display:inline-flex;align-items:center;gap:5px;min-height:44px;padding:0 14px;border-radius:999px;background:none;border:1px solid var(--border-strong);color:var(--secondary-text-color);overflow-wrap:anywhere;text-align:start}
  #rooms button:focus-visible{outline:2px solid var(--primary-text-color);outline-offset:2px}
  #rooms button[aria-pressed=true]{border-color:var(--primary-color);color:var(--primary-text-color)}
  @supports (background:color-mix(in srgb,red 10%,transparent)){#rooms button[aria-pressed=true]{background:color-mix(in srgb,var(--primary-color) 14%,transparent)}}
  #rooms button[aria-pressed=true]:disabled{opacity:1}
  #rooms button[aria-pressed=true]::before{content:"";flex:none;width:14px;height:14px;background:var(--primary-color);-webkit-mask:${A} center/contain no-repeat;mask:${A} center/contain no-repeat}
  #rooms button[aria-pressed=false]:disabled{border-style:dashed}
  #talk{display:flex;flex-direction:column;align-items:center;gap:10px;margin:0 auto;padding:6px 24px;border:0;background:none;color:var(--primary-text-color);font-weight:600;touch-action:none;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none;-webkit-tap-highlight-color:transparent}
  #talk:focus-visible{outline:none}
  #talk::before{content:"";width:76px;height:76px;border-radius:50%;background:var(--primary-color) ${k} center/36px no-repeat;box-shadow:0 2px 6px rgba(0,0,0,.24);transition:background-color .15s,transform .15s}
  #talk:focus-visible::before{outline:2px solid var(--primary-text-color);outline-offset:3px}
  #talk.starting::before{opacity:.7}
  #talk.live::before{background-color:var(--error-color);transform:scale(1.06);animation:ring 1.3s ease-out infinite}
  #talk.finishing::before{background-color:var(--secondary-text-color)}
  @keyframes ring{from{box-shadow:0 0 0 0 var(--error-color)}to{box-shadow:0 0 0 18px transparent}}
  @media (prefers-reduced-motion:reduce){#talk.live::before{animation:none}}
  #status{margin:14px 0 0;text-align:center;color:var(--secondary-text-color)}
  #status:empty{display:none}
  #status.spoken{position:absolute;width:1px;height:1px;margin:0;overflow:hidden;clip-path:inset(50%)}
  #results{display:flex;flex-wrap:wrap;justify-content:center;gap:6px;list-style:none;margin:14px 0 0;padding:0}
  #results:empty{display:none}
  #results .offline,#results .interrupted,#results .failed{--accent:var(--error-color)}
</style>
<ha-card id="card">
  <div class="head"><span class="mark" aria-hidden="true">${v}</span><span id="title"></span></div>
  <div class="box">
    <div class="cap" id="cap"></div>
    <div id="rooms" role="group"></div>
    <button id="talk" type="button"></button>
    <div aria-live="polite"><p id="status"></p><ul id="results"></ul></div>
  </div>
</ha-card>`, M = () => x.some((e) => e in window), N = (e) => window.haPaneldV2?.postMessage(JSON.stringify({ type: e })), P = () => window.isSecureContext && !!navigator.mediaDevices?.getUserMedia, F = null;
function I(e) {
	F === e && (F = null, e.asked && N("broadcastStop")), e.processor && (e.processor.onaudioprocess = null, e.processor.disconnect());
	for (let t of e.stream?.getTracks() ?? []) t.stop();
	e.context?.close().catch(() => {}), e.processor = e.stream = e.context = null;
}
var L = class extends HTMLElement {
	#e;
	#t;
	#n;
	#r = o("broadcast", "en");
	#i = null;
	#a = !1;
	#o = null;
	#s = null;
	#c = /* @__PURE__ */ new Set();
	#l = null;
	#u = null;
	#d = [];
	#f = !1;
	#p = (e) => this.shadowRoot.querySelector(`#${e}`);
	static getStubConfig() {
		return {};
	}
	static getConfigForm() {
		return { schema: [{
			name: "title",
			selector: { text: {} }
		}] };
	}
	constructor() {
		super(), this.attachShadow({ mode: "open" }), this.shadowRoot.innerHTML = j;
		let e = this.#p("talk");
		e.addEventListener("pointerdown", (t) => {
			t.button === 0 && (t.preventDefault(), e.setPointerCapture(t.pointerId), this.#S(t.pointerId));
		});
		for (let t of [
			"pointerup",
			"pointercancel",
			"lostpointercapture",
			"blur"
		]) e.addEventListener(t, this.#k);
		e.addEventListener("keydown", (e) => {
			(e.key === " " || e.key === "Enter") && (e.preventDefault(), e.repeat || this.#S());
		}), e.addEventListener("pointermove", (e) => {
			e.pointerType !== "touch" && !(e.buttons & 1) && this.#l && e.pointerId === this.#l.pointer && this.#k();
		}), e.addEventListener("keyup", this.#k), e.addEventListener("contextmenu", (e) => e.preventDefault());
	}
	setConfig(e) {
		this.#t = typeof e?.title == "string" ? e.title : void 0, this.#M();
	}
	getCardSize() {
		return 3;
	}
	set hass(e) {
		this.#e = e;
		let t = e.locale?.language ?? e.language;
		t !== this.#n && (this.#n = t, this.#r = o("broadcast", t), this.#M()), this.#m();
	}
	connectedCallback() {
		this.#m();
	}
	disconnectedCallback() {
		this.#k(), this.#f && this.#h("removeEventListener"), this.#f = !1, clearTimeout(this.#s);
	}
	#m() {
		this.#f || !this.#e || !this.isConnected || (this.#f = !0, this.#h("addEventListener"), this.#v(), N("broadcastQuery"));
	}
	#h(e) {
		window.haPaneldV2?.[e]("message", this.#C), this.#e.connection[e]("ready", this.#v), this.#e.connection[e]("disconnected", this.#_), document[e]("visibilitychange", this.#g);
		for (let t of ["pagehide", "blur"]) window[e](t, this.#k);
	}
	#g = () => {
		document.visibilityState === "hidden" ? this.#k() : (N("broadcastQuery"), this.#l || this.#v());
	};
	#_ = () => {
		this.#l && this.#A(["connectionLost"]);
	};
	#v = async () => {
		try {
			this.#i = await this.#e.callWS({ type: "panel_assistant/broadcast/rooms" }), this.#a = !1;
		} catch {
			this.#a = !0;
		}
		this.#u?.[0] === "pickRoom" && this.#y()?.some((e) => this.#x(e)) && (this.#u = null), this.#M();
	};
	#y() {
		return this.#i?.filter((e) => e.id !== this.#o);
	}
	#b() {
		return M() ? !!this.#o : P();
	}
	#x(e) {
		return e.available && !this.#c.has(e.id);
	}
	#S(e = null) {
		if (this.#l || F || !this.#e || !this.#b()) return;
		let t = this.#y();
		if (!t?.length) {
			this.#v();
			return;
		}
		let n = t.filter((e) => this.#x(e)), { connection: r } = this.#e;
		this.#d = [], this.#u = n.length ? r.connected === !1 ? ["connectionLost"] : null : ["pickRoom"], this.#u ? n.length || this.#v() : (this.#l = {
			phase: "starting",
			pointer: e,
			rooms: n,
			connection: r,
			source: this.#o,
			pending: [],
			framer: g(),
			frames: 0,
			maxSeconds: 60
		}, this.#l.source ? (F = this.#l, this.#T(this.#l)) : (this.#l.context = new AudioContext(), this.#l.context.resume().catch(() => {}), this.#w(this.#l))), this.#M();
	}
	#C = ({ data: e }) => {
		let t = JSON.parse(e), n = this.#l;
		if (t.type === "broadcastState") this.#o = t.room, clearTimeout(this.#s), !t.room && this.#f && (this.#s = setTimeout(() => N("broadcastQuery"), T)), this.#M();
		else if (!n?.asked) return;
		else if (t.type === "broadcastTalk" && n.phase === "starting") {
			if (t.ok) {
				n.phase = "live", this.#M();
				return;
			}
			F = null, this.#A([E[t.reason] ?? "startFailed"]);
		} else t.type === "broadcastEnded" && n.phase === "live" && (F = null, this.#k());
	};
	async #w(e) {
		try {
			if (e.stream = await navigator.mediaDevices.getUserMedia({ audio: {
				channelCount: 1,
				echoCancellation: !0,
				noiseSuppression: !0,
				autoGainControl: !0
			} }), this.#l !== e) {
				I(e);
				return;
			}
			let { context: t } = e, n = h(t.sampleRate, m), r = e.processor = t.createScriptProcessor(4096, 1, 1), i = t.createGain();
			i.gain.value = 0, r.onaudioprocess = (t) => this.#E(e, n(t.inputBuffer.getChannelData(0))), t.createMediaStreamSource(e.stream).connect(r), r.connect(i), i.connect(t.destination);
		} catch {
			this.#l === e && this.#A(["microphoneFailed"]);
		}
	}
	#T(e) {
		e.subscription = e.connection.subscribeMessage((t) => this.#O(e, t), {
			type: "panel_assistant/broadcast/start",
			rooms: e.rooms.map((e) => e.id),
			...e.source && { source: e.source }
		}, { resubscribe: !1 }), e.subscription.catch((t) => {
			this.#l === e && this.#A([E[t?.code] ?? "startFailed"]);
		});
	}
	#E(e, t) {
		e.phase === "starting" && (e.phase = "live", this.#T(e), this.#M());
		let n = e.framer.push(t);
		e.frames += n.length, e.pending.push(...n), this.#D(e), e.pending.length > S && e.pending.splice(0, e.pending.length - S), e.frames * 640 >= e.maxSeconds * 16e3 && (this.#u = ["limitReached", { seconds: e.maxSeconds }], this.#k());
	}
	#D(e) {
		if (e.handler === void 0) return;
		let { socket: t } = e.connection;
		for (let n of e.pending.splice(0)) t.send(_(e.handler, n));
		e.phase === "finishing" && t.send(_(e.handler));
	}
	#O(e, t) {
		this.#l === e && (t.kind === "ready" ? (e.handler = t.handler, e.maxSeconds = t.max_seconds, e.source && (e.asked = !0, N("broadcastTalk")), this.#D(e)) : t.kind === "end" && (this.#d = e.rooms.map((e) => ({
			id: e.id,
			name: e.name,
			result: t.heard?.includes(e.id) ? "heard" : t.rooms[e.id]
		})), this.#A(this.#u)));
	}
	#k = () => {
		let e = this.#l;
		e && e.phase !== "finishing" && (e.phase === "starting" ? this.#A(["nothingSent"]) : (e.phase = "finishing", I(e), e.pending.push(...e.framer.flush()), e.timer = setTimeout(() => this.#A(["noResult"]), C), this.#D(e), this.#M()));
	};
	#A(e) {
		let t = this.#l;
		this.#l = null, this.#u = e, clearTimeout(t.timer), I(t), t.subscription?.then((e) => e()).catch(() => {}), this.#M(), this.#v();
	}
	#j() {
		let e = this.#r;
		if (!this.#l) {
			if (!this.#b()) return M() ? e.panelApp : e.needsHttps;
			if (!this.#u && !this.#i && this.#a) return e.roomsFailed;
			if (!this.#u && this.#y()?.length === 0) return e.noRooms;
		}
		return this.#u ? s(e[this.#u[0]], this.#u[1] ?? {}) : "";
	}
	#M() {
		let e = this.#r;
		c(this.#p("title"), this.#t ?? e.heading), l(this.#p("rooms"), "aria-label", e.rooms);
		let t = f(this.#p("rooms"), this.#y() ?? [], (e) => e.id, (e) => JSON.stringify([e, this.#n]), (t) => {
			let n = p("button", t.available ? t.name : s(e.roomOffline, { room: t.name }));
			return n.setAttribute("type", "button"), n.addEventListener("click", () => {
				!t.available || this.#l || (this.#c.delete(t.id) || this.#c.add(t.id), this.#l || (this.#u = null), this.#M());
			}), n;
		});
		c(this.#p("cap"), e.rooms), u(this.#p("cap"), !t.length);
		let n = this.#l?.rooms;
		for (let e of t) l(e, "aria-pressed", String(n ? n.some((t) => t.id === e.item.id) : this.#x(e.item))), d(e, !!n || !e.item.available);
		let r = this.#p("talk"), i = this.#l?.phase;
		c(r, e[i ?? "idle"]), l(r, "class", i), d(r, !this.#b());
		let a = this.#j();
		c(this.#p("status"), a || e[i]), l(this.#p("status"), "class", !a && i ? "spoken" : null), f(this.#p("results"), this.#d, (e) => e.id, (e) => JSON.stringify([e, this.#n]), (t) => p("li", s(e.result, {
			room: t.name,
			result: e[w[t.result] ?? w.failed]
		}), `pill ${D.has(t.result) ? "" : "dot "}${w[t.result] ? t.result : "failed"}`));
	}
};
if (customElements.whenDefined("home-assistant").then(() => {
	customElements.get(b) || customElements.define(b, L);
}), window.customCards ??= [], !window.customCards.some((e) => e.type === b)) {
	let { heading: e, description: t } = o("broadcast", document.documentElement?.lang);
	window.customCards.push({
		type: b,
		name: e,
		description: t,
		preview: !0
	});
}
export { x as PANEL_APP_GLOBALS };
