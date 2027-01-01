# Elden PVP Tracker 1.0.23.0

- De nouveaux graphiques résument vos résultats dans les statistiques, le choix du personnage et les fiches des joueurs.
- Dans Historique et Joueurs, les graphiques tiennent compte de tous les résultats filtrés dès l’ouverture, sans défilement.
- Si vous participez au classement, le tracker précharge les trois modes et toutes les fiches en arrière-plan.
- Annuler la récupération d’une installation conserve votre connexion Steam.
- Dans la fenêtre de participation au classement, « Oui, autoriser » et les autres boutons restent visibles quand le texte défile ou qu’un message apparaît. Sur petit écran, le panneau de profil se replie sans modifier votre préférence.
- Si la copie de la sauvegarde du personnage manque ou n’est plus à jour, le tracker tente de la relire. Si le jeu sauvegarde pendant la validation, vous devez confirmer à nouveau.
- Si l’autorisation est bloquée, le tracker explique pourquoi et propose de réessayer, d’actualiser la liste ou de choisir un personnage. Si plusieurs personnages correspondent, c’est vous qui choisissez.
- L’invitation au classement vous guide dès le choix du personnage. Si vous avez déjà donné votre accord pour ce personnage, ouvrez « Conditions du classement » pour terminer l’inscription.
- Ouvrir la fenêtre ou refuser la participation laisse le suivi actif. Pour autoriser le personnage, attendez la fin du combat, puis cliquez sur « Arrêter le suivi ». Si un combat commence entre-temps, le suivi continue.
- Les participants peuvent revoir les conditions et confirmer l’envoi des résultats sans réactiver le partage de la langue.
- Le refus concerne le personnage choisi. Sous « Tous les personnages », vous pouvez désactiver la participation de toute l’installation et choisir de conserver ou de retirer les données publiées.
- Le nouveau diagnostic local distingue l’accord enregistré pour le personnage de l’état de sa sauvegarde. Il indique les blocages et le dernier état de synchronisation connu. Le rapport copié depuis la fenêtre d’autorisation précise aussi si le personnage a changé, si vous pouvez confirmer et, en cas d’échec, quel code d’erreur est apparu.
- Dans les réglages du classement ou la fenêtre d’autorisation, cliquez sur « Copier le diagnostic », puis faites Ctrl+V dans Steam. Si la copie est bloquée, le texte est déjà sélectionné pour Ctrl+C.
- Vous pouvez consulter le rapport avant de le partager. Il ne contient ni pseudo, ni identifiant Steam, ni jeton, ni chemin de fichier. Le tracker ne l’envoie jamais automatiquement.
- La FAQ détaille les étapes de l’inscription, de l’autorisation du personnage à la connexion Steam en passant par les conditions. Elle indique aussi où copier le diagnostic.
- Dans la version de développement, si la migration d’une ancienne installation locale est bloquée, l’avertissement s’affiche correctement et le diagnostic reste accessible.
- Le guide de démarrage ouvre directement le choix du personnage, le profil et les réglages du classement.
- Échap ferme la sélection pendant la lecture de la sauvegarde. La fenêtre reste fermée quand la lecture se termine.
- Utilisez Tab, Entrée et Espace dans le menu, plus compact sur les petits écrans. Les catégories de joueurs sont plus faciles à sélectionner.
- En cas d’échec au démarrage, vous pouvez réessayer. Un aperçu de notification incomplet ne bloque plus le chargement.
- Actualiser la page préserve le suivi en cours. Si l’enregistrement du démarrage automatique échoue, le dernier choix confirmé reste affiché avec un message d’erreur.
- Après une interruption de la connexion locale, le journal reprend au dernier événement reçu. Les réponses tardives de la session précédente sont ignorées.
- Le lanceur Windows réessaie de lire son état si le fichier est momentanément inaccessible.
- Sous Windows, le tracker démarre la capture dès qu’il est prêt à recevoir la première image pour éviter de la perdre. Si la scène reste immobile, il peut attendre jusqu’à 15 secondes avant de relancer la capture.
- En mode automatique, le tracker écarte les images de secours noires avant la lecture du texte. Les fondus au noir ne déclenchent plus de fausse alerte de jeu masqué.
- Le tracker relance plus vite la capture si elle ne répond plus alors que le jeu bouge, ou si elle reste noire pendant une seconde alors que le jeu est visible.
- Si la capture échoue, le tracker revérifie la fenêtre du jeu et la présence d’un overlay avant de passer à la capture de secours. Cette vérification évite d’analyser le mauvais écran.
- Si une capture manque ou si le chargement de la page suivante échoue, vous pouvez réessayer sans fermer l’interface ni perdre les captures déjà affichées.
- La galerie évite les doublons lors du chargement. Les captures en direct occupent moins de mémoire et vos images enregistrées restent disponibles.

<!-- release-notes-i18n:start -->

<details>
<summary>English (en)</summary>

<!-- release-notes-lang:en -->
- New charts show your results in Statistics, character selection and player profiles.
- History and Players charts include all filtered results as soon as you open the page, without scrolling.
- If you participate in the leaderboard, the tracker preloads all three modes and every player profile in the background.
- Canceling installation recovery keeps you signed in to Steam.
- The leaderboard consent buttons, including “Yes, allow”, stay visible when you scroll or a message appears. On small screens, the profile panel collapses without changing your preference.
- If the local copy of your character’s save is missing or outdated, the tracker tries to read it again. If the game saves while you confirm, you’ll need to confirm again.
- When consent is blocked, the tracker explains why and offers to retry, refresh the list or select a character. If more than one character matches, you decide which one to use.
- The leaderboard invitation guides you through character selection. If you stop partway through, open “Leaderboard terms” to resume without authorizing the same character again.
- Opening the dialog or declining leaves tracking on. To give consent, wait until the fight ends, then choose to stop tracking. If a fight starts in the meantime, tracking continues.
- Existing participants can review the terms and confirm result uploads without turning language sharing back on.
- Declining applies to the selected character. Under “All characters”, you can stop participating entirely and choose whether to keep or remove published data.
- A new local report shows your character’s saved consent separately from the status of the game save. It also lists what’s blocking participation and the last known sync status. When copied from the consent dialog, it also shows whether the character changed, whether you can confirm and any recent consent error code.
- In leaderboard settings or the consent dialog, click “Copy diagnostics”, then press Ctrl+V in Steam. If copying is blocked, the text is already selected for Ctrl+C.
- You can review the report before sharing. It excludes player names, Steam IDs, tokens and file paths. Nothing is sent automatically.
- The FAQ walks you through character consent, the terms and Steam sign-in in order, and shows where to copy diagnostics.
- In the development build, a blocked migration from an older local installation now shows the warning correctly and keeps diagnostics available.
- The getting started guide now opens character selection, your profile and leaderboard settings directly.
- Press Esc to close character selection while the save is being read. It stays closed when the read finishes.
- Use Tab, Enter and Space to navigate the menu, now more compact on small screens. Player categories are easier to select.
- You can retry if startup fails. An incomplete notification preview no longer blocks loading.
- Refreshing the page keeps tracking active. If the auto-start setting fails to save, the last confirmed choice stays visible with an error message.
- After a local interruption, the log resumes from the last event received. Late responses from a previous session are ignored.
- The Windows launcher retries reading its status file if it’s briefly unavailable.
- Windows capture is less likely to miss the first frame of a static window. If the scene stays still, the tracker can wait up to 15 seconds before restarting capture.
- In automatic mode, the tracker skips black fallback frames before reading text. Fades to black no longer trigger false alerts that the game is hidden.
- The tracker restarts capture sooner if it stops responding while the game is moving, or stays black for a second while the game is visible.
- After a capture failure, the tracker rechecks the game window and any overlay before using screen capture as a fallback to avoid reading the wrong screen.
- If a screenshot is missing or the next page times out, you can retry without closing the interface or losing the screenshots already on screen.
- The gallery avoids duplicates as it loads. Live screenshots use less memory without removing saved images.
<!-- /release-notes-lang:en -->

</details>

<details>
<summary>Deutsch (de)</summary>

<!-- release-notes-lang:de -->
- Neue Diagramme zeigen deine Ergebnisse in der Statistik, bei der Charakterauswahl und in den Spielerprofilen.
- Die Diagramme im Verlauf und in der Spielerliste berücksichtigen sofort alle gefilterten Ergebnisse, ohne dass du scrollen musst.
- Wenn du an der Rangliste teilnimmst, lädt der Tracker alle drei Modi und sämtliche Spielerprofile im Hintergrund vor.
- Wenn du die Wiederherstellung einer Installation abbrichst, bleibst du bei Steam angemeldet.
- Die Schaltflächen für die Ranglistenteilnahme, einschließlich „Ja, erlauben“, bleiben beim Scrollen und bei Meldungen sichtbar. Auf kleinen Bildschirmen klappt die Profilleiste ein, ohne die Einstellung zu ändern.
- Fehlt die lokale Kopie des Spielstands deines Charakters oder ist sie veraltet, liest der Tracker den Spielstand erneut ein. Speichert das Spiel während der Bestätigung, musst du noch einmal zustimmen.
- Bei einer Sperre erklärt der Tracker den Grund. Du kannst es erneut versuchen, die Liste aktualisieren oder einen Charakter auswählen. Bei mehreren Treffern entscheidest du selbst.
- Die Einladung zur Rangliste führt dich durch die Charakterauswahl. Unter „Ranglistenbedingungen“ kannst du später fortfahren, ohne denselben Charakter erneut freizugeben.
- Beim Öffnen oder Ablehnen läuft die Aufzeichnung weiter. Warte für die Freigabe das Kampfende ab und fordere dann den Stopp an. Beginnt inzwischen ein Kampf, läuft die Aufzeichnung weiter.
- Wer schon teilnimmt, kann die Bedingungen erneut lesen und der Ergebnisübermittlung zustimmen, ohne die Sprachfreigabe wieder einzuschalten.
- Eine Ablehnung gilt für den ausgewählten Charakter. Unter „Alle Charaktere“ kannst du die Teilnahme ganz beenden und veröffentlichte Daten behalten oder entfernen lassen.
- Der neue lokale Diagnosebericht zeigt die gespeicherte Zustimmung für den Charakter getrennt vom Zustand des Spielstands. Er nennt auch Hindernisse und den letzten bekannten Synchronisierungsstatus. Die Kopie aus dem Zustimmungsfenster enthält zusätzlich Angaben zu einem möglichen Charakterwechsel, zur Verfügbarkeit der Bestätigung und zum letzten Fehlercode.
- Klicke in den Ranglisteneinstellungen oder im Zustimmungsfenster auf „Diagnose kopieren“ und drücke in Steam Strg+V. Ist das Kopieren blockiert, ist der Text bereits für Strg+C markiert.
- Du kannst den Bericht vor dem Teilen prüfen. Er enthält keine Spielernamen, Steam-IDs, Token oder Dateipfade. Es wird nichts automatisch gesendet.
- Die FAQ erklärt die Reihenfolge von Charakterfreigabe, Zustimmung zu den Bedingungen und Steam-Anmeldung und zeigt, wo du die Diagnose kopierst.
- In der Entwicklungsversion erscheint bei einer blockierten Migration einer älteren lokalen Installation wieder der richtige Hinweis. Die Diagnose bleibt verfügbar.
- Die Einstiegshilfe öffnet direkt die Charakterauswahl, dein Profil und die Ranglisteneinstellungen.
- Mit Esc schließt du die Charakterauswahl auch beim Lesen des Spielstands. Danach bleibt sie geschlossen.
- Im kompakten Menü kannst du mit Tab, Eingabe- und Leertaste navigieren. Spielerkategorien lassen sich leichter auswählen.
- Schlägt der Start fehl, kannst du es erneut versuchen. Eine unvollständige Benachrichtigungsvorschau blockiert das Laden nicht mehr.
- Beim Neuladen läuft die Aufzeichnung weiter. Lässt sich die Autostart-Einstellung nicht speichern, bleibt die letzte bestätigte Auswahl mit einer Fehlermeldung sichtbar.
- Nach einer lokalen Unterbrechung wird das Protokoll ab dem letzten empfangenen Ereignis fortgesetzt. Verspätete Antworten der vorherigen Sitzung werden ignoriert.
- Der Windows-Launcher liest seine Statusdatei erneut, wenn sie kurzzeitig nicht verfügbar ist.
- Die Windows-Aufnahme erfasst das erste Bild eines unbewegten Fensters zuverlässiger. Bleibt die Szene unverändert, wartet der Tracker bis zu 15 Sekunden, bevor er die Aufnahme neu startet.
- Im Automatikmodus verwirft der Tracker schwarze Bilder der Ersatzaufnahme vor der Texterkennung. Schwarzblenden lösen keine falsche Meldung mehr aus, das Spiel sei verdeckt.
- Der Tracker startet die Aufnahme schneller neu, wenn sie trotz Bewegung im Spiel nicht mehr reagiert oder bei sichtbarem Spiel eine Sekunde lang schwarz bleibt.
- Nach einem Aufnahmefehler prüft der Tracker das Spielfenster und mögliche Overlays erneut, bevor er auf die Bildschirmaufnahme zurückgreift. So vermeidet er es, den falschen Bildschirm auszuwerten.
- Fehlt ein Screenshot oder dauert die nächste Seite zu lange, kannst du es erneut versuchen. Die Oberfläche bleibt offen und die bisherigen Bilder bleiben sichtbar.
- Die Galerie vermeidet Duplikate beim Laden. Live-Aufnahmen belegen weniger Arbeitsspeicher. Gespeicherte Bilder bleiben erhalten.
<!-- /release-notes-lang:de -->

</details>

<details>
<summary>Italiano (it)</summary>

<!-- release-notes-lang:it -->
- Nuovi grafici mostrano i risultati nelle statistiche, nella scelta del personaggio e nei profili dei giocatori.
- I grafici di Cronologia e Giocatori includono subito tutti i risultati filtrati, senza dover scorrere la pagina.
- Se partecipi alla classifica, il tracker precarica in background tutte e tre le modalità e tutti i profili dei giocatori.
- Se annulli il recupero di un’installazione, rimani connesso a Steam.
- I pulsanti per partecipare alla classifica, incluso «Sì, autorizza», restano visibili quando scorri il testo o compare un messaggio. Sugli schermi piccoli il pannello del profilo si chiude senza cambiare la tua preferenza.
- Se la copia locale del salvataggio del personaggio manca o non è aggiornata, il tracker prova a rileggerlo. Se il gioco salva durante la conferma, devi confermare di nuovo.
- Se non puoi dare il consenso, il tracker spiega il motivo e propone di riprovare, aggiornare l’elenco o scegliere un personaggio. Se ci sono più corrispondenze, scegli tu.
- L’invito alla classifica ti guida nella scelta del personaggio. Se interrompi la procedura, riprendi da «Condizioni della classifica» senza autorizzare di nuovo lo stesso personaggio.
- Aprire la finestra o rifiutare non interrompe il monitoraggio. Per autorizzare il personaggio, attendi la fine del combattimento e chiedi di fermare il monitoraggio. Se nel frattempo inizia uno scontro, il monitoraggio continua.
- Chi partecipa già può rileggere le condizioni e confermare l’invio dei risultati senza riattivare la condivisione della lingua.
- Il rifiuto vale per il personaggio selezionato. Da «Tutti i personaggi» puoi interrompere la partecipazione e decidere se mantenere o rimuovere i dati pubblicati.
- La nuova diagnosi locale distingue il consenso registrato per il personaggio dallo stato del salvataggio. Mostra anche gli ostacoli alla partecipazione e l’ultimo stato di sincronizzazione noto. Se copi il rapporto dalla finestra di consenso, indica anche se il personaggio è cambiato, se puoi confermare e l’eventuale ultimo codice di errore.
- Nelle impostazioni della classifica o nella finestra di consenso, fai clic su «Copia diagnosi» e premi Ctrl+V su Steam. Se la copia è bloccata, il testo è già selezionato per Ctrl+C.
- Puoi leggere il rapporto prima di condividerlo. Non contiene nomi dei giocatori, ID Steam, token o percorsi di file. Nessun invio automatico.
- Le FAQ spiegano in quale ordine autorizzare il personaggio, accettare le condizioni e accedere a Steam e dove copiare la diagnosi.
- Nella versione di sviluppo, se la migrazione da una vecchia installazione locale si blocca, l’avviso appare correttamente e la diagnosi resta accessibile.
- La guida introduttiva apre direttamente la selezione del personaggio, il profilo e le impostazioni della classifica.
- Con Esc puoi chiudere la selezione durante la lettura del salvataggio. La finestra resta chiusa al termine.
- Naviga nel menu compatto con Tab, Invio e Spazio. Le categorie dei giocatori sono più facili da selezionare.
- Se l’avvio fallisce puoi riprovare. Un’anteprima incompleta della notifica non blocca più il caricamento.
- Aggiornare la pagina mantiene attivo il monitoraggio. Se il salvataggio dell’avvio automatico fallisce, resta visibile l’ultima scelta confermata con un messaggio di errore.
- Dopo un’interruzione locale il registro riprende dall’ultimo evento ricevuto. Le risposte tardive della sessione precedente vengono ignorate.
- Il programma di avvio di Windows riprova a leggere il file di stato se è momentaneamente inaccessibile.
- La cattura di Windows registra con maggiore affidabilità il primo fotogramma di una finestra statica. Se la scena è ferma, il tracker può attendere fino a 15 secondi prima di riavviare la cattura.
- In modalità automatica, il tracker scarta i fotogrammi neri della cattura di riserva prima di leggere il testo. Le dissolvenze in nero non fanno più apparire falsi avvisi di gioco nascosto.
- Il tracker riavvia prima la cattura se non risponde mentre il gioco è in movimento o se resta nera per un secondo mentre il gioco è visibile.
- Dopo un errore, il tracker ricontrolla la finestra del gioco e gli eventuali overlay prima di usare la cattura dello schermo di riserva, per evitare di analizzare lo schermo sbagliato.
- Se manca un’immagine o la pagina successiva tarda a rispondere, puoi riprovare senza chiudere l’interfaccia né perdere le immagini già visibili.
- La galleria evita i duplicati durante il caricamento. Le acquisizioni in diretta usano meno memoria e le immagini salvate restano intatte.
<!-- /release-notes-lang:it -->

</details>

<details>
<summary>Español (España) (es-es)</summary>

<!-- release-notes-lang:es-es -->
- Nuevos gráficos muestran tus resultados en las estadísticas, la selección de personaje y los perfiles de los jugadores.
- Los gráficos de Historial y Jugadores incluyen desde el principio todos los resultados filtrados, sin tener que desplazarte por la página.
- Si participas en la clasificación, el tracker precarga en segundo plano los tres modos y todos los perfiles de los jugadores.
- Si cancelas la recuperación de una instalación, tu sesión de Steam sigue abierta.
- Los botones de autorización de la clasificación, incluido «Sí, autorizar», siguen visibles al desplazarte por el texto o al aparecer un mensaje. En pantallas pequeñas, el panel del perfil se pliega sin cambiar tu preferencia.
- Si falta la copia local de la partida guardada del personaje o está desactualizada, el tracker intenta volver a leerla. Si el juego guarda la partida durante la confirmación, tendrás que confirmar de nuevo.
- Si no puedes dar tu autorización, el tracker explica el motivo y te permite reintentar, actualizar la lista o elegir un personaje. Si hay varias coincidencias, tú decides.
- La invitación a la clasificación te guía al elegir personaje. Si lo dejas a medias, vuelve a «Condiciones de la clasificación» sin repetir la autorización.
- Abrir la ventana o rechazar la participación mantiene el seguimiento activo. Para autorizar, espera al final del combate y solicita detenerlo. Si empieza otro combate, el seguimiento continúa.
- Si ya participas, puedes revisar las condiciones y confirmar el envío de resultados sin volver a compartir el idioma.
- El rechazo solo afecta al personaje elegido. En «Todos los personajes» puedes dejar de participar por completo y decidir si conservas o retiras los datos publicados.
- El nuevo diagnóstico local distingue la autorización guardada del personaje del estado de la partida guardada. También indica qué impide participar y el último estado de sincronización conocido. Si copias el informe desde la ventana de autorización, también indica si ha cambiado el personaje, si puedes confirmar y el último código de error, si lo hay.
- En los ajustes de la clasificación o en la ventana de autorización, pulsa «Copiar diagnóstico» y luego Ctrl+V en Steam. Si la copia está bloqueada, el texto ya está seleccionado para pulsar Ctrl+C.
- Puedes revisar el informe antes de compartirlo. No incluye nombres de jugadores, identificadores de Steam, tokens ni rutas de archivos. No se envía nada automáticamente.
- Las preguntas frecuentes explican el orden de la autorización, la aceptación de las condiciones y el acceso a Steam, y dónde copiar el diagnóstico.
- En la versión de desarrollo, si se bloquea la migración de una instalación local anterior, el aviso se muestra correctamente y el diagnóstico sigue disponible.
- La guía inicial abre directamente la selección de personaje, el perfil y los ajustes de la clasificación.
- Con Esc puedes cerrar la selección mientras se lee la partida. La ventana no se vuelve a abrir al terminar.
- Usa Tab, Intro y Espacio en el menú compacto. Es más fácil seleccionar las categorías de jugadores.
- Si falla el inicio, puedes reintentarlo. Una vista previa incompleta de la notificación ya no bloquea la carga.
- Recargar la página mantiene el seguimiento activo. Si no se guarda el ajuste de inicio automático, verás el error y la última opción confirmada.
- Tras un corte local, el registro continúa desde el último evento recibido e ignora las respuestas tardías de la sesión anterior.
- El lanzador de Windows vuelve a leer su archivo de estado si está temporalmente inaccesible.
- La captura de Windows recoge con mayor fiabilidad la primera imagen de una ventana estática. Si la escena no cambia, el tracker puede esperar hasta 15 segundos antes de reiniciar la captura.
- En modo automático, el tracker descarta las imágenes negras de la captura de respaldo antes de leer el texto. Los fundidos a negro ya no generan falsos avisos de que el juego está oculto.
- El tracker reinicia antes la captura si deja de responder mientras hay movimiento en el juego o si permanece en negro un segundo con el juego visible.
- Tras un fallo, el tracker vuelve a comprobar la ventana del juego y las superposiciones antes de recurrir a la captura de pantalla para evitar analizar la pantalla equivocada.
- Si falta una captura o la página siguiente tarda demasiado, puedes reintentarlo sin cerrar la interfaz ni perder las capturas visibles.
- La galería evita duplicados al cargar. Las capturas en directo consumen menos memoria y las imágenes guardadas se conservan.
<!-- /release-notes-lang:es-es -->

</details>

<details>
<summary>Español (América) (es-mx)</summary>

<!-- release-notes-lang:es-mx -->
- Consulta tus resultados en las nuevas gráficas de estadísticas, selección de personaje y perfiles de jugadores.
- Al abrir Historial o Jugadores, las gráficas ya incluyen todos los resultados filtrados, sin tener que bajar por la página.
- Si participas en la clasificación, el tracker carga en segundo plano los tres modos y todos los perfiles de jugadores.
- Si cancelas la recuperación de una instalación, tu sesión de Steam sigue activa.
- Los botones para autorizar la participación en la clasificación, entre ellos «Sí, autorizar», siguen visibles al desplazarte o al aparecer un mensaje. En pantallas pequeñas, el panel del perfil se contrae sin cambiar tu preferencia.
- Si la copia local del archivo de guardado del personaje falta o está desactualizada, el tracker intenta leerlo otra vez. Si el juego guarda mientras confirmas, debes volver a confirmar.
- Si la autorización está bloqueada, el tracker te explica por qué y te permite volver a intentar, actualizar la lista o seleccionar un personaje. Si hay varias coincidencias, tú eliges.
- La invitación a la clasificación te ayuda a elegir personaje. Puedes retomar el proceso en «Condiciones de la clasificación» sin volver a autorizar al mismo personaje.
- El seguimiento sigue activo al abrir la ventana o rechazar la participación. Para autorizar, espera a que termine el combate y solicita detener el seguimiento. Si empieza otro combate, el seguimiento continúa.
- Si ya participas, puedes revisar las condiciones y aprobar el envío de resultados sin reactivar el uso compartido del idioma.
- El rechazo se aplica al personaje seleccionado. En «Todos los personajes» puedes dejar de participar con todos y elegir si mantienes o eliminas los datos publicados.
- El nuevo diagnóstico local muestra por separado la autorización registrada para el personaje y el estado del archivo de guardado. También indica qué impide participar y el último estado de sincronización conocido. La copia desde la ventana de autorización también indica si cambió el personaje, si puedes confirmar y el último código de error, si lo hubo.
- En la configuración de la clasificación o en la ventana de autorización, haz clic en «Copiar diagnóstico» y presiona Ctrl+V en Steam. Si se bloquea la copia, el texto ya está seleccionado para usar Ctrl+C.
- Puedes revisar el reporte antes de compartirlo. No contiene nombres de jugadores, ID de Steam, tokens ni rutas de archivos. No se envía nada automáticamente.
- Las preguntas frecuentes indican cómo autorizar al personaje, aceptar las condiciones e iniciar sesión en Steam, en ese orden, y dónde copiar el diagnóstico.
- En la versión de desarrollo, si se bloquea la migración de una instalación local anterior, el aviso aparece correctamente y el diagnóstico sigue disponible.
- La guía de inicio abre directamente la selección de personaje, el perfil y la configuración de la clasificación.
- Presiona Esc para cerrar la selección mientras se lee la partida guardada. La ventana permanece cerrada al terminar.
- Recorre el menú compacto con Tab, Enter y Espacio. Ahora es más fácil elegir las categorías de jugadores.
- Si falla el inicio, puedes volver a intentarlo. Una vista previa incompleta de la notificación ya no impide la carga.
- Actualizar la página mantiene el seguimiento activo. Si falla el guardado del inicio automático, aparece un aviso junto a la última opción confirmada.
- Tras un corte local, el registro retoma el último evento recibido e ignora las respuestas tardías de la sesión anterior.
- El iniciador de Windows vuelve a intentar leer el archivo de estado si no está disponible por un momento.
- La captura de Windows registra con mayor fiabilidad la primera imagen de una ventana estática. Si la escena no cambia, el tracker puede esperar hasta 15 segundos antes de reiniciar la captura.
- En modo automático, el tracker descarta las imágenes negras de la captura de respaldo antes de leer el texto. Las transiciones a negro ya no generan avisos falsos de que el juego está oculto.
- El tracker reinicia la captura más rápido si deja de responder mientras hay movimiento en el juego o si permanece en negro durante un segundo con el juego visible.
- Tras un error de captura, el tracker vuelve a revisar la ventana del juego y cualquier interfaz superpuesta antes de recurrir a la captura de pantalla para evitar analizar la pantalla incorrecta.
- Si falta una captura o la siguiente página tarda demasiado, puedes reintentar sin cerrar la interfaz ni perder las capturas que ya ves.
- La galería evita duplicados al cargar. Las capturas en vivo usan menos memoria y las imágenes guardadas se conservan.
<!-- /release-notes-lang:es-mx -->

</details>

<details>
<summary>Português (Brasil) (pt-br)</summary>

<!-- release-notes-lang:pt-br -->
- Novos gráficos mostram seus resultados nas estatísticas, na seleção de personagem e nos perfis dos jogadores.
- Os gráficos de Histórico e Jogadores já incluem todos os resultados filtrados ao abrir a página, sem precisar rolar a tela.
- Se você participa da classificação, o tracker pré-carrega os três modos e todos os perfis de jogadores em segundo plano.
- Cancelar a recuperação de uma instalação mantém sua sessão do Steam ativa.
- Os botões de autorização do ranking, inclusive “Sim, autorizar”, continuam visíveis quando você rola o texto ou aparece uma mensagem. Em telas pequenas, o painel do perfil é recolhido sem alterar sua preferência.
- Se a cópia local do jogo salvo do personagem estiver ausente ou desatualizada, o tracker tenta ler o arquivo novamente. Se o jogo salvar durante a confirmação, você precisará confirmar de novo.
- Quando a autorização está bloqueada, o tracker explica o motivo e permite tentar de novo, atualizar a lista ou escolher um personagem. Se houver várias correspondências, você decide.
- O convite para o ranking orienta você na escolha do personagem. Retome a inscrição em “Termos da classificação” sem precisar autorizar o mesmo personagem de novo.
- Abrir a janela ou recusar mantém o monitoramento ativo. Para autorizar, espere a luta acabar e solicite a parada. Se outra luta começar nesse intervalo, o monitoramento continua.
- Quem já participa pode rever os termos e confirmar o envio dos resultados sem voltar a compartilhar o idioma.
- A recusa vale para o personagem selecionado. Em “Todos os personagens”, você pode encerrar a participação de todos e manter ou remover os dados publicados.
- O novo diagnóstico local mostra separadamente a autorização registrada para o personagem e o estado do jogo salvo. Também indica o que impede a participação e o último estado de sincronização conhecido. Ao copiar pela janela de autorização, você também vê se o personagem mudou, se pode confirmar e o último código de erro, se houver.
- Nas configurações do ranking ou na janela de autorização, clique em “Copiar diagnóstico” e pressione Ctrl+V no Steam. Se a cópia for bloqueada, o texto já estará selecionado para usar Ctrl+C.
- Você pode conferir o relatório antes de compartilhá-lo. Ele não inclui nomes de jogadores, IDs do Steam, tokens ou caminhos de arquivos. Nada é enviado automaticamente.
- As perguntas frequentes mostram a ordem para autorizar o personagem, aceitar os termos e entrar no Steam, além de indicar onde copiar o diagnóstico.
- Na versão de desenvolvimento, se a migração de uma instalação local antiga for bloqueada, o aviso aparece corretamente e o diagnóstico continua disponível.
- O guia inicial abre diretamente a seleção de personagem, o perfil e as configurações do ranking.
- Use Esc para fechar a seleção durante a leitura do jogo salvo. A janela continua fechada ao final da leitura.
- Navegue pelo menu compacto com Tab, Enter e Espaço. Ficou mais fácil selecionar as categorias de jogadores.
- Se a inicialização falhar, você pode tentar de novo. Uma prévia incompleta da notificação não bloqueia mais o carregamento.
- Recarregar a página mantém o monitoramento ativo. Se a opção de início automático não for salva, a última escolha confirmada aparece junto com o erro.
- Após uma interrupção local, o registro continua do último evento recebido e ignora respostas atrasadas da sessão anterior.
- O iniciador do Windows tenta ler o arquivo de status novamente se ele ficar indisponível por um instante.
- A captura do Windows registra o primeiro quadro de uma janela estática com mais confiabilidade. Se a cena não mudar, o tracker pode aguardar até 15 segundos antes de reiniciar a captura.
- No modo automático, o tracker descarta imagens pretas da captura alternativa antes de ler o texto. Transições para uma tela preta não geram mais alertas falsos de que o jogo está oculto.
- O tracker reinicia a captura mais rápido se ela parar de responder enquanto há movimento no jogo ou ficar preta por um segundo com o jogo visível.
- Após uma falha, o tracker verifica novamente a janela do jogo e possíveis sobreposições antes de recorrer à captura de tela para evitar analisar a tela errada.
- Se faltar uma captura ou a próxima página demorar demais, tente de novo sem fechar a interface nem perder as capturas na tela.
- A galeria evita duplicatas ao carregar. As capturas ao vivo usam menos memória e as imagens salvas são mantidas.
<!-- /release-notes-lang:pt-br -->

</details>

<details>
<summary>Polski (pl)</summary>

<!-- release-notes-lang:pl -->
- Nowe wykresy pokazują wyniki w statystykach, przy wyborze postaci i w profilach graczy.
- Wykresy w historii i na liście graczy od razu uwzględniają wszystkie odfiltrowane wyniki, bez przewijania strony.
- Jeśli bierzesz udział w rankingu, tracker wczytuje w tle wszystkie trzy tryby oraz profile wszystkich graczy.
- Po anulowaniu odzyskiwania instalacji sesja Steam pozostaje aktywna.
- Przyciski zgody na udział w rankingu, w tym „Tak, zezwól”, są widoczne podczas przewijania i po wyświetleniu komunikatu. Na małych ekranach panel profilu zwija się bez zmiany ustawień.
- Gdy brakuje lokalnej kopii zapisu gry dla postaci lub kopia jest nieaktualna, tracker próbuje ponownie odczytać zapis. Jeśli gra zapisze postęp w trakcie potwierdzania, trzeba potwierdzić ponownie.
- Gdy nie można wyrazić zgody, tracker wyjaśnia przyczynę i pozwala ponowić próbę, odświeżyć listę lub wybrać postać. Jeśli pasuje kilka postaci, wybór należy do Ciebie.
- Zaproszenie do rankingu prowadzi przez wybór postaci. W sekcji „Warunki rankingu” możesz wznowić zgłoszenie bez ponownego udzielania zgody dla tej samej postaci.
- Otwarcie okna ani odmowa nie zatrzymują śledzenia. Aby wyrazić zgodę, po walce wybierz zatrzymanie śledzenia. Jeśli w tym czasie rozpocznie się walka, śledzenie pozostanie aktywne.
- Uczestnicy mogą ponownie przeczytać warunki i potwierdzić wysyłanie wyników bez ponownego udostępniania języka.
- Odmowa dotyczy wybranej postaci. W sekcji „Wszystkie postacie” możesz zrezygnować z udziału wszystkich postaci i zachować lub usunąć opublikowane dane.
- Nowy lokalny raport diagnostyczny osobno pokazuje zapisaną zgodę dla postaci i stan zapisu gry. Wskazuje też przeszkody w uczestnictwie i ostatni znany stan synchronizacji. Kopia z okna zgody zawiera też informacje o zmianie postaci, dostępności potwierdzenia i ewentualnym kodzie ostatniego błędu.
- W ustawieniach rankingu lub oknie zgody kliknij „Kopiuj raport diagnostyczny”, a następnie naciśnij Ctrl+V na Steamie. Jeśli kopiowanie jest zablokowane, tekst jest już zaznaczony. Wystarczy nacisnąć Ctrl+C.
- Raport można przejrzeć przed udostępnieniem. Nie zawiera nazw graczy, identyfikatorów Steam, tokenów ani ścieżek plików. Nic nie jest wysyłane automatycznie.
- FAQ wyjaśnia kolejność udzielania zgody dla postaci, akceptowania warunków i logowania do Steam oraz wskazuje, gdzie skopiować raport diagnostyczny.
- W wersji rozwojowej blokada migracji ze starszej instalacji lokalnej wyświetla teraz właściwe ostrzeżenie, a diagnostyka pozostaje dostępna.
- Poradnik otwiera bezpośrednio wybór postaci, profil i ustawienia rankingu.
- Klawisz Esc zamyka wybór postaci podczas odczytu zapisu gry. Po odczycie okno pozostaje zamknięte.
- Do obsługi kompaktowego menu służą Tab, Enter i spacja. Łatwiej też wybrać kategorie graczy.
- Po błędzie uruchamiania możesz spróbować ponownie. Niepełny podgląd powiadomienia nie blokuje już ładowania.
- Odświeżenie strony zachowuje aktywne śledzenie. Jeśli zapis ustawienia autostartu się nie uda, widać błąd i ostatni potwierdzony wybór.
- Po lokalnej przerwie dziennik wznawia pracę od ostatniego odebranego zdarzenia. Spóźnione odpowiedzi z poprzedniej sesji są pomijane.
- Program uruchamiający w Windows ponawia odczyt chwilowo niedostępnego pliku stanu.
- Przechwytywanie w Windows rzadziej pomija pierwszą klatkę nieruchomego okna. Jeśli scena się nie zmienia, tracker może poczekać do 15 sekund przed ponownym uruchomieniem przechwytywania.
- W trybie automatycznym tracker pomija czarne klatki z zapasowej metody przechwytywania przed odczytem tekstu. Przejścia do czerni nie powodują już fałszywych alertów o ukryciu gry.
- Tracker szybciej wznawia przechwytywanie, gdy przestaje ono reagować mimo ruchu w grze lub obraz pozostaje czarny przez sekundę przy widocznej grze.
- Po błędzie tracker ponownie sprawdza okno gry i nakładki przed przejściem na przechwytywanie ekranu, aby nie analizować niewłaściwego ekranu.
- Jeśli brakuje zrzutu lub kolejna strona ładuje się zbyt długo, możesz ponowić próbę bez zamykania interfejsu i utraty widocznych zrzutów.
- Galeria pomija duplikaty podczas ładowania. Bieżące zrzuty zużywają mniej pamięci, a zapisane obrazy pozostają bez zmian.
<!-- /release-notes-lang:pl -->

</details>

<details>
<summary>Русский (ru)</summary>

<!-- release-notes-lang:ru -->
- Новые графики показывают результаты в статистике, при выборе персонажа и в профилях игроков.
- Графики в истории и списке игроков сразу учитывают все результаты по выбранным фильтрам. Прокручивать страницу не нужно.
- Если вы участвуете в рейтинге, трекер заранее загружает в фоне данные всех трёх режимов и профили всех игроков.
- При отмене восстановления установки подключение к Steam сохраняется.
- Кнопки согласия на участие в рейтинге, включая «Да, разрешить», остаются видны при прокрутке и появлении сообщений. На небольших экранах панель профиля сворачивается без изменения настроек.
- Если локальная копия сохранения персонажа отсутствует или устарела, трекер пытается снова прочитать сохранение. Если игра сохраняет прогресс во время подтверждения, потребуется подтвердить выбор ещё раз.
- Если дать согласие не удаётся, трекер объясняет причину и предлагает повторить попытку, обновить список или выбрать персонажа. Если совпадений несколько, выбор остаётся за вами.
- Приглашение в рейтинг помогает выбрать персонажа. В разделе «Условия рейтинга» можно продолжить оформление без повторного согласия для того же персонажа.
- Открытие окна и отказ не прерывают отслеживание. Для согласия дождитесь конца боя и запросите остановку. Если за это время начнётся бой, отслеживание продолжится.
- Участники могут перечитать условия и подтвердить отправку результатов, не включая заново передачу данных о языке.
- Отказ касается выбранного персонажа. В разделе «Все персонажи» можно прекратить участие всех персонажей и сохранить или удалить опубликованные данные.
- Новый локальный отчёт отдельно показывает согласие для персонажа и состояние сохранения игры. В нём также указаны препятствия для участия и последнее известное состояние синхронизации. В копии из окна согласия также указано, сменился ли персонаж, доступно ли подтверждение и был ли код ошибки при последней попытке.
- В настройках рейтинга или окне согласия нажмите «Скопировать отчёт», затем Ctrl+V в Steam. Если копирование заблокировано, текст уже выделен для Ctrl+C.
- Перед отправкой отчёт можно просмотреть. В нём нет имён игроков, идентификаторов Steam, токенов или путей к файлам. Автоматической отправки нет.
- В справке указано, в каком порядке разрешить участие персонажа, принять условия и войти в Steam, а также где скопировать отчёт диагностики.
- В версии для разработки при блокировке переноса данных из старой локальной установки теперь корректно отображается предупреждение и остаётся доступна диагностика.
- Из вводного руководства можно сразу перейти к выбору персонажа, профилю и настройкам рейтинга.
- Клавиша Esc закрывает выбор персонажа во время чтения сохранения. После чтения окно остаётся закрытым.
- В компактном меню работают Tab, Enter и пробел. Выбирать категории игроков стало проще.
- Если запуск не удался, можно повторить попытку. Неполное изображение уведомления больше не мешает загрузке.
- При обновлении страницы отслеживание продолжается. Если настройку автозапуска сохранить не удалось, видны сообщение об ошибке и последний подтверждённый выбор.
- После локального сбоя журнал продолжает запись с последнего полученного события. Запоздалые ответы из прошлой сессии игнорируются.
- Программа запуска для Windows повторяет чтение файла состояния, если он временно недоступен.
- При захвате окна в Windows первый кадр статичной сцены теряется реже. Если изображение не меняется, трекер может подождать до 15 секунд перед перезапуском захвата.
- В автоматическом режиме трекер отбрасывает чёрные кадры резервного захвата до распознавания текста. Затемнение экрана больше не вызывает ложных уведомлений о том, что игра скрыта.
- Трекер быстрее перезапускает захват, если тот перестаёт отвечать при движении в игре или в течение секунды выдаёт чёрный кадр при видимом окне игры.
- После сбоя трекер повторно проверяет окно игры и наличие оверлеев, прежде чем перейти к резервному захвату экрана. Это помогает избежать анализа другого экрана.
- Если снимок отсутствует или следующая страница долго не отвечает, повторите попытку. Интерфейс останется открытым, а загруженные снимки останутся на экране.
- При загрузке галерея исключает дубликаты. Текущие снимки занимают меньше оперативной памяти, сохранённые изображения остаются на месте.
<!-- /release-notes-lang:ru -->

</details>

<details>
<summary>日本語 (ja)</summary>

<!-- release-notes-lang:ja -->
- 統計画面、キャラクター選択画面、プレイヤープロフィールに戦績を示すグラフを追加しました。
- 履歴とプレイヤー一覧のグラフには、スクロールしなくても最初から絞り込み条件に合うすべての結果が反映されます。
- ランキングに参加している場合、3つのモードと全プレイヤーのプロフィールをバックグラウンドで事前に読み込みます。
- インストールの復元をキャンセルしても、Steamへの接続が維持されます。
- ランキング参加の確認画面では、スクロール中やメッセージの表示中も「はい、許可」などのボタンが見えるようになりました。小さな画面では、設定を変えずにプロフィールパネルを折りたたみます。
- キャラクターのセーブデータのローカルコピーがない場合や古い場合は、再読み込みを試みます。確認中にゲームがセーブされた場合は、もう一度確認が必要です。
- 許可できない場合は理由が表示され、状況に応じて再試行、一覧の更新、キャラクターの選択ができます。候補が複数ある場合はご自身で選べます。
- ランキングへの招待からキャラクターを選べます。途中で閉じても「ランキングの条件」から再開でき、同じキャラクターを再度許可する必要はありません。
- 画面を開いたり参加を断ったりしても追跡は続きます。参加を許可するには戦闘終了後に追跡の停止を選んでください。その間に戦闘が始まった場合は追跡を続けます。
- 参加中の方は、言語の共有を再び有効にせずに、規約を見直して結果の送信に同意できます。
- 参加の拒否は選択中のキャラクターに適用されます。「すべてのキャラクター」では全員の参加を停止し、公開済みのデータを残すか削除するか選べます。
- 新しいローカル診断では、キャラクターごとに記録された同意とセーブデータの状態を別々に確認できます。参加を妨げている要因と直近の同期状態も表示します。参加の確認画面からコピーすると、キャラクター変更の有無、確認ボタンが押せるかどうか、直近のエラーコードも含まれます。
- ランキング設定または参加の確認画面で「診断結果をコピー」をクリックし、Steam で Ctrl+V を押してください。コピーがブロックされた場合は、テキストが選択された状態で Ctrl+C を押せます。
- 共有前にレポートを確認できます。プレイヤー名、Steam ID、トークン、ファイルパスは含まれず、自動送信もされません。
- よくある質問に、キャラクターの参加許可、規約への同意、Steam へのサインインの手順と、診断結果をコピーする場所を記載しました。
- 開発版では、以前のローカル環境からの移行が進まない場合も警告が正しく表示され、診断を利用できます。
- 入門ガイドからキャラクター選択、プロフィール、ランキング設定を直接開けます。
- セーブデータの読み込み中に Esc キーでキャラクター選択を閉じると、読み込み完了後も閉じたままになります。
- コンパクトなメニューを Tab、Enter、スペースキーで操作できます。プレイヤーのカテゴリーも選びやすくなりました。
- 起動に失敗した場合は再試行できます。通知のプレビューが不完全でも読み込みが進みます。
- ページを更新しても追跡は続きます。自動開始の設定を保存できなかった場合は、前回確定した設定とエラーを表示します。
- ローカル接続の一時的な切断後は、最後に受信したイベントからログを再開し、前のセッションから遅れて届いた応答を無視します。
- Windows ランチャーは状態ファイルを一時的に開けない場合に読み込みを再試行します。
- Windows のウィンドウキャプチャで、静止画面の最初のフレームを取りこぼしにくくなりました。画面に変化がなければ、キャプチャの再起動まで最大 15 秒待機できます。
- 自動モードでは、予備のキャプチャで得た黒い画像を文字認識の前に除外します。暗転時にゲームが隠れたという誤った通知が出なくなりました。
- ゲーム画面が動いているのにキャプチャが応答しない場合や、ゲームが見えているのにキャプチャが 1 秒間黒いままの場合に、より早くキャプチャを再起動します。
- キャプチャに失敗した場合は、別の画面を読み取らないよう、予備の画面キャプチャに切り替える前にゲームウィンドウとオーバーレイを再確認します。
- スクリーンショットが見つからない場合や次のページがタイムアウトした場合、画面を閉じずに表示中の画像を残したまま再試行できます。
- ギャラリーの読み込み時に画像の重複を防ぎます。保存済みの画像を削除せずに、ライブキャプチャのメモリ使用量を削減しました。
<!-- /release-notes-lang:ja -->

</details>

<details>
<summary>한국어 (ko)</summary>

<!-- release-notes-lang:ko -->
- 통계, 캐릭터 선택 화면, 플레이어 프로필에 전적을 보여 주는 새 그래프를 추가했습니다.
- 기록과 플레이어 화면을 열면 스크롤하지 않아도 필터에 맞는 모든 결과가 그래프에 반영됩니다.
- 순위표에 참여하면 세 가지 모드와 모든 플레이어 프로필을 백그라운드에서 미리 불러옵니다.
- 설치 복구를 취소해도 Steam 연결이 유지됩니다.
- 순위표 참여 동의 창에서 스크롤하거나 메시지가 표시될 때도 ‘예, 허용’ 등의 버튼이 계속 보입니다. 작은 화면에서는 기존 설정을 바꾸지 않고 프로필 패널을 접습니다.
- 캐릭터 저장 데이터의 로컬 사본이 없거나 오래된 경우 트래커가 다시 읽기를 시도합니다. 확인 도중 게임이 저장되면 다시 확인해야 합니다.
- 동의할 수 없을 때는 이유와 함께 다시 시도, 목록 새로 고침 또는 캐릭터 선택 방법을 안내합니다. 일치하는 캐릭터가 여러 명이면 직접 선택할 수 있습니다.
- 순위표 초대에서 캐릭터를 선택할 수 있습니다. 도중에 닫아도 ‘순위표 조건’에서 같은 캐릭터를 다시 승인하지 않고 이어서 진행할 수 있습니다.
- 창을 열거나 참여를 거절해도 추적은 계속됩니다. 참여를 허용하려면 전투가 끝난 후 추적 중지를 요청하세요. 그사이 전투가 시작되면 추적이 계속됩니다.
- 기존 참여자는 언어 공유를 다시 켜지 않고도 약관을 검토하고 결과 전송에 동의할 수 있습니다.
- 참여 거절은 선택한 캐릭터에만 적용됩니다. ‘모든 캐릭터’에서 전체 참여를 중단하고 공개된 데이터를 유지하거나 삭제할 수 있습니다.
- 새 로컬 진단 보고서에는 캐릭터별로 기록된 동의 여부와 저장 데이터 상태가 따로 표시됩니다. 참여를 막는 원인과 마지막으로 확인된 동기화 상태도 볼 수 있습니다. 동의 창에서 복사하면 캐릭터 변경 여부, 확인 가능 여부 및 마지막 오류 코드도 포함됩니다.
- 순위표 설정이나 동의 창에서 ‘진단 결과 복사’를 클릭한 뒤 Steam에서 Ctrl+V를 누르세요. 복사가 차단되면 텍스트가 자동으로 선택되므로 Ctrl+C를 누르면 됩니다.
- 공유하기 전에 보고서를 확인할 수 있습니다. 플레이어 이름, Steam ID, 토큰 및 파일 경로는 포함되지 않으며 자동으로 전송되지 않습니다.
- 자주 묻는 질문에 캐릭터 승인, 약관 동의, Steam 로그인 순서와 진단 결과를 복사하는 위치를 안내했습니다.
- 개발 버전에서 이전 로컬 설치의 데이터 이전이 차단되면 경고가 올바르게 표시되고 진단 기능도 계속 사용할 수 있습니다.
- 시작 가이드에서 캐릭터 선택, 프로필, 순위표 설정을 바로 열 수 있습니다.
- 저장 데이터를 읽는 동안 Esc 키로 캐릭터 선택 창을 닫으면 읽기가 끝나도 창이 다시 열리지 않습니다.
- 간결해진 메뉴에서 Tab, Enter, 스페이스바를 사용할 수 있습니다. 플레이어 분류도 더 쉽게 선택할 수 있습니다.
- 시작에 실패하면 다시 시도할 수 있습니다. 알림 미리 보기가 불완전해도 로딩이 진행됩니다.
- 페이지를 새로 고쳐도 추적이 유지됩니다. 자동 시작 설정 저장에 실패하면 마지막으로 확인된 설정과 오류 메시지가 표시됩니다.
- 로컬 연결이 잠시 끊겨도 마지막으로 받은 이벤트부터 기록을 이어갑니다. 이전 세션에서 늦게 도착한 응답은 무시합니다.
- Windows 실행 프로그램은 상태 파일을 일시적으로 열 수 없을 때 다시 읽습니다.
- Windows에서 정지된 창의 첫 프레임을 더 안정적으로 캡처합니다. 화면에 변화가 없으면 캡처를 다시 시작하기 전에 최대 15초까지 기다릴 수 있습니다.
- 자동 모드에서는 텍스트를 인식하기 전에 예비 캡처의 검은 프레임을 제외합니다. 화면이 어두워지는 전환 중에 게임이 가려졌다는 잘못된 알림이 더 이상 나타나지 않습니다.
- 게임 화면이 움직이는데 캡처가 응답하지 않거나 게임이 보이는데도 캡처 화면이 1초 동안 검은 상태로 유지되면 캡처를 더 빨리 다시 시작합니다.
- 캡처에 실패하면 다른 화면을 잘못 읽지 않도록 예비 화면 캡처를 사용하기 전에 게임 창과 오버레이를 다시 확인합니다.
- 스크린샷이 없거나 다음 페이지 응답 시간이 초과되어도 화면을 닫지 않고 기존 이미지를 유지한 채 다시 시도할 수 있습니다.
- 갤러리를 불러올 때 중복을 방지합니다. 실시간 캡처에 사용하는 메모리를 줄였으며 저장된 이미지는 그대로 유지됩니다.
<!-- /release-notes-lang:ko -->

</details>

<details>
<summary>简体中文 (zh-cn)</summary>

<!-- release-notes-lang:zh-cn -->
- 统计页面、角色选择界面和玩家资料中新增了展示战绩的图表。
- 打开历史记录或玩家页面时，图表就会显示符合筛选条件的全部结果，无需向下滚动。
- 参与排行榜后，追踪器会在后台预加载三种模式的数据和所有玩家的资料。
- 取消恢复安装后，Steam 仍会保持连接。
- 在排行榜参与确认窗口中，滚动文字或出现提示时，“是，允许”等按钮仍然可见。小屏幕上会自动收起个人资料面板，不影响原有设置。
- 如果角色存档的本地副本缺失或已过期，追踪器会尝试重新读取存档。如果游戏在确认期间保存了进度，需要再次确认。
- 如果无法授权，追踪器会说明原因，并根据情况提供重试、刷新列表或选择角色的选项。如果有多个匹配的角色，由你亲自选择。
- 可从排行榜邀请直接选择角色。中途退出后，打开“排行榜条款”即可继续，无需再次授权同一角色。
- 打开窗口或拒绝参与时，追踪仍会继续。若要授权，请等战斗结束后再请求停止追踪。如果期间开始了新的战斗，追踪将继续。
- 已参与的玩家可以重新查看条款并同意上传战斗结果，无需重新开启语言共享。
- 拒绝仅对当前角色生效。在“所有角色”中可停止全部角色的参与，并选择保留或移除已发布的数据。
- 新的本地诊断报告会分别显示角色已记录的授权和存档状态，还会列出阻碍参与的原因及最近一次已知的同步状态。从授权窗口复制时，报告还会说明角色是否已更换、能否确认，以及最近的错误代码（如有）。
- 在排行榜设置或授权窗口中点击“复制诊断报告”，然后在 Steam 中按 Ctrl+V。如果复制被阻止，文本会自动选中，按 Ctrl+C 即可复制。
- 分享前可以查看报告。报告不含玩家昵称、Steam ID、令牌或文件路径，也不会自动发送。
- 常见问题说明了授权角色、同意条款和登录 Steam 的先后顺序，以及在哪里复制诊断报告。
- 在开发版中，如果从旧版迁移本地数据时遇到阻碍，警告会正确显示，诊断功能仍然可用。
- 入门指南可直接打开角色选择、个人资料和排行榜设置。
- 读取存档时可按 Esc 关闭角色选择窗口。读取完成后，窗口不会自动重新打开。
- 紧凑菜单支持 Tab、回车键和空格键，玩家分类也更容易选择。
- 启动失败时可重试。通知预览不完整也不会阻止加载。
- 刷新页面时追踪仍会继续。如果自动启动设置保存失败，会显示错误提示并保留上次确认的选项。
- 本地连接短暂中断后，日志从上次收到的事件继续记录，并忽略上次会话延迟到达的响应。
- Windows 启动器会在状态文件暂时无法访问时重新尝试读取。
- Windows 窗口捕获现在能更可靠地获取静止画面的第一帧。如果画面没有变化，追踪器在重启捕获前最多可等待 15 秒。
- 在自动模式下，追踪器会在文字识别前过滤备用捕获产生的黑帧。画面淡出变黑时，不再误报游戏窗口被遮挡。
- 如果游戏画面仍在变化但捕获无响应，或游戏画面可见但捕获结果持续黑屏一秒，追踪器会更快地重启捕获。
- 捕获失败后，追踪器会在切换到备用屏幕捕获前重新检查游戏窗口和叠加层，避免读取错误的屏幕。
- 如果截图缺失或下一页加载超时，可直接重试，无需关闭界面，已显示的截图也会保留。
- 图库加载时会避免重复显示截图。实时截图占用的内存更少，已保存的图片不会被删除。
<!-- /release-notes-lang:zh-cn -->

</details>

<details>
<summary>繁體中文 (zh-tw)</summary>

<!-- release-notes-lang:zh-tw -->
- 統計頁面、角色選擇畫面和玩家檔案新增了顯示戰績的圖表。
- 開啟歷史紀錄或玩家頁面時，圖表就會涵蓋所有符合篩選條件的結果，無須向下捲動。
- 參與排行榜後，追蹤器會在背景預先載入三種模式的資料和所有玩家的檔案。
- 取消還原安裝後，Steam 仍會保持連線。
- 在排行榜參與授權視窗中，捲動文字或顯示訊息時，「是，允許」等按鈕仍會保持可見。小螢幕會自動收合個人檔案面板，不會變更原本的偏好設定。
- 如果角色存檔的本機副本遺失或已過期，追蹤器會嘗試重新讀取存檔。如果遊戲在確認期間儲存進度，您需要再次確認。
- 若無法授權，追蹤器會說明原因，並視情況提供重試、重新整理清單或選擇角色的選項。若有多個相符的角色，由您自行選擇。
- 您可以從排行榜邀請直接選擇角色。中途離開後，開啟「排行榜條款」即可繼續，無須再次授權同一角色。
- 開啟視窗或拒絕參加時，追蹤仍會繼續。若要授權，請等戰鬥結束再要求停止追蹤。若期間開始另一場戰鬥，追蹤會持續進行。
- 已參加的玩家可以重新檢閱條款並同意上傳戰鬥結果，無須再次啟用語言分享。
- 拒絕僅適用於選取的角色。您可以在「所有角色」中停止所有角色的參與，並選擇保留或移除已發佈的資料。
- 新的本機診斷報告會分別顯示角色已記錄的授權與存檔狀態，也會列出無法參與的原因及最近一次已知的同步狀態。從授權視窗複製時，報告還會顯示角色是否已變更、能否確認，以及最近的錯誤代碼（如有）。
- 在排行榜設定或授權視窗中按一下「複製診斷報告」，然後在 Steam 中按 Ctrl+V。若複製功能遭到封鎖，系統會自動選取文字，按 Ctrl+C 即可複製。
- 分享前可先檢視報告。報告不含玩家暱稱、Steam ID、權杖或檔案路徑，也不會自動傳送。
- 常見問題說明了授權角色、同意條款及登入 Steam 的先後順序，也指出在哪裡複製診斷報告。
- 在開發版中，若從舊版移轉本機資料時受阻，警告會正確顯示，且仍可使用診斷功能。
- 入門指南可直接開啟角色選擇、個人檔案和排行榜設定。
- 讀取存檔時可按 Esc 關閉角色選擇視窗。讀取完成後，視窗不會自行重新開啟。
- 精簡的選單支援 Tab、Enter 和空白鍵，玩家類別也更容易選取。
- 啟動失敗時可以重試。即使通知預覽不完整也能繼續載入。
- 重新整理頁面時追蹤仍會繼續。若自動啟動設定儲存失敗，會顯示錯誤訊息並保留上次確認的選項。
- 本機連線短暫中斷後，記錄會從上次收到的事件接續，並忽略上次工作階段延遲送達的回應。
- Windows 啟動程式會在暫時無法存取狀態檔案時再次嘗試讀取。
- Windows 視窗擷取現在能更穩定地取得靜止畫面的第一個影格。如果畫面維持不變，追蹤器可在重新啟動擷取前等待最多 15 秒。
- 自動模式會在辨識文字前排除備用擷取方式產生的全黑影格。畫面淡出轉黑時，不再誤報遊戲視窗遭到遮蔽。
- 若遊戲畫面仍在變動而擷取功能停止回應，或遊戲畫面可見但擷取結果持續全黑一秒，追蹤器會更快重新啟動擷取。
- 擷取失敗後，追蹤器會在切換至備用螢幕擷取前重新檢查遊戲視窗和覆蓋介面，以免讀取錯誤的螢幕。
- 若缺少螢幕擷取畫面或下一頁載入逾時，您可以直接重試，無須關閉介面，已顯示的圖片也會保留。
- 圖庫載入時會避免重複顯示圖片。即時擷取使用的記憶體更少，已儲存的圖片仍會保留。
<!-- /release-notes-lang:zh-tw -->

</details>

<details>
<summary>ไทย (th)</summary>

<!-- release-notes-lang:th -->
- เพิ่มกราฟแสดงผลงานในหน้าสถิติ หน้าต่างเลือกตัวละคร และโปรไฟล์ผู้เล่น
- กราฟในหน้าประวัติและหน้าผู้เล่นแสดงผลทั้งหมดที่ตรงกับตัวกรองทันทีที่เปิดหน้า โดยไม่ต้องเลื่อนดู
- หากเข้าร่วมการจัดอันดับ ตัวติดตามจะโหลดข้อมูลทั้งสามโหมดและโปรไฟล์ผู้เล่นทุกคนไว้ล่วงหน้าในเบื้องหลัง
- เมื่อยกเลิกการกู้คืนการติดตั้ง การเชื่อมต่อกับ Steam จะยังคงอยู่
- ปุ่มยืนยันการเข้าร่วมการจัดอันดับ รวมถึง “ใช่ อนุญาต” ยังมองเห็นได้เมื่อเลื่อนข้อความหรือมีข้อความแจ้งเตือน บนหน้าจอเล็ก แผงโปรไฟล์จะพับเก็บโดยไม่เปลี่ยนค่าที่ตั้งไว้
- หากสำเนาไฟล์เซฟของตัวละครในเครื่องหายไปหรือไม่เป็นปัจจุบัน ตัวติดตามจะลองอ่านไฟล์เซฟอีกครั้ง หากเกมบันทึกระหว่างการยืนยัน คุณต้องยืนยันอีกครั้ง
- หากให้สิทธิ์ไม่ได้ ตัวติดตามจะแจ้งสาเหตุและเสนอให้ลองอีกครั้ง รีเฟรชรายการ หรือเลือกตัวละคร หากตรงกันหลายตัว คุณจะเป็นผู้เลือกเอง
- คำเชิญเข้าร่วมอันดับจะพาคุณไปเลือกตัวละคร หากหยุดกลางคัน ให้กลับมาที่ “เงื่อนไขอันดับ” เพื่อทำต่อโดยไม่ต้องอนุญาตตัวละครเดิมอีกครั้ง
- การเปิดหน้าต่างหรือปฏิเสธไม่ทำให้การติดตามหยุดลง หากต้องการอนุญาต ให้รอจนจบการต่อสู้แล้วจึงขอหยุดติดตาม หากเริ่มต่อสู้ในระหว่างนั้น ระบบจะติดตามต่อไป
- ผู้ที่เข้าร่วมอยู่แล้วสามารถอ่านเงื่อนไขอีกครั้งและยืนยันการส่งผลการต่อสู้ได้โดยไม่ต้องเปิดการแชร์ภาษาอีก
- การปฏิเสธมีผลเฉพาะตัวละครที่เลือก ใน “ตัวละครทั้งหมด” คุณสามารถยุติการเข้าร่วมของทุกตัวละครและเลือกเก็บหรือลบข้อมูลที่เผยแพร่แล้ว
- รายงานการวินิจฉัยในเครื่องแบบใหม่แสดงการอนุญาตที่บันทึกไว้สำหรับตัวละครแยกจากสถานะไฟล์เซฟ พร้อมระบุสิ่งที่ขัดขวางการเข้าร่วมและสถานะการซิงค์ล่าสุดที่ทราบ หากคัดลอกจากหน้าต่างขออนุญาต รายงานจะระบุด้วยว่ามีการเปลี่ยนตัวละครหรือไม่ ยืนยันได้หรือไม่ และรหัสข้อผิดพลาดล่าสุดถ้ามี
- ในหน้าตั้งค่าการจัดอันดับหรือหน้าต่างขออนุญาต ให้คลิก “คัดลอกรายงานการวินิจฉัย” แล้วกด Ctrl+V ใน Steam หากการคัดลอกถูกบล็อก ระบบจะเลือกข้อความไว้ให้แล้ว เพียงกด Ctrl+C
- คุณตรวจสอบรายงานก่อนแชร์ได้ รายงานไม่มีชื่อผู้เล่น รหัส Steam โทเคน หรือเส้นทางไฟล์ และไม่มีการส่งข้อมูลโดยอัตโนมัติ
- คำถามที่พบบ่อยอธิบายลำดับการอนุญาตตัวละคร การยอมรับเงื่อนไข และการเข้าสู่ระบบ Steam พร้อมบอกตำแหน่งที่คัดลอกรายงานการวินิจฉัยได้
- ในรุ่นพัฒนา หากย้ายข้อมูลจากการติดตั้งเดิมในเครื่องไม่ได้ คำเตือนจะแสดงอย่างถูกต้องและยังเปิดการวินิจฉัยได้
- คู่มือเริ่มต้นเปิดหน้าเลือกตัวละคร โปรไฟล์ และการตั้งค่าอันดับได้โดยตรง
- กด Esc เพื่อปิดหน้าเลือกตัวละครระหว่างอ่านไฟล์เซฟ เมื่ออ่านเสร็จ หน้าต่างจะไม่เปิดขึ้นมาอีก
- ใช้ Tab, Enter และ Space ในเมนูแบบกะทัดรัดได้ และเลือกหมวดหมู่ผู้เล่นได้ง่ายขึ้น
- หากเริ่มแอปไม่สำเร็จ คุณลองใหม่ได้ ภาพตัวอย่างการแจ้งเตือนที่ไม่สมบูรณ์จะไม่ขัดขวางการโหลดอีกต่อไป
- การรีเฟรชหน้าไม่หยุดการติดตาม หากบันทึกการตั้งค่าเริ่มอัตโนมัติไม่สำเร็จ ระบบจะแสดงตัวเลือกที่ยืนยันล่าสุดพร้อมข้อความแจ้งข้อผิดพลาด
- เมื่อการเชื่อมต่อในเครื่องกลับมา บันทึกจะต่อจากเหตุการณ์ล่าสุดที่ได้รับและข้ามคำตอบที่มาช้าจากเซสชันก่อน
- ตัวเปิดแอปบน Windows จะลองอ่านไฟล์สถานะใหม่หากเปิดไฟล์ไม่ได้ชั่วคราว
- การจับภาพบน Windows จับเฟรมแรกของหน้าต่างที่แสดงภาพนิ่งได้แม่นยำขึ้น หากฉากไม่เปลี่ยน ตัวติดตามจะรอได้สูงสุด 15 วินาทีก่อนเริ่มจับภาพใหม่
- ในโหมดอัตโนมัติ ตัวติดตามจะข้ามเฟรมสีดำจากการจับภาพสำรองก่อนอ่านข้อความ การจางภาพเป็นสีดำจะไม่ทำให้เกิดการแจ้งเตือนผิดว่าเกมถูกซ่อนอีกต่อไป
- ตัวติดตามจะเริ่มจับภาพใหม่เร็วขึ้นเมื่อการจับภาพไม่ตอบสนองทั้งที่ภาพในเกมยังเคลื่อนไหว หรือเมื่อภาพที่จับได้เป็นสีดำตลอดหนึ่งวินาทีทั้งที่ยังมองเห็นเกม
- หากจับภาพไม่สำเร็จ ตัวติดตามจะตรวจสอบหน้าต่างเกมและโอเวอร์เลย์อีกครั้งก่อนใช้การจับภาพหน้าจอสำรอง เพื่อหลีกเลี่ยงการวิเคราะห์ผิดหน้าจอ
- หากไม่พบภาพหน้าจอหรือหน้าถัดไปโหลดนานเกินไป คุณลองใหม่ได้โดยไม่ต้องปิดหน้าต่างและยังเห็นภาพที่โหลดไว้
- แกลเลอรีจะข้ามภาพซ้ำขณะโหลด การจับภาพสดใช้หน่วยความจำน้อยลงและยังคงเก็บภาพที่บันทึกไว้
<!-- /release-notes-lang:th -->

</details>

<details>
<summary>العربية (ar)</summary>

<!-- release-notes-lang:ar -->
- تعرض رسوم بيانية جديدة نتائجك في الإحصاءات وشاشة اختيار الشخصية وملفات اللاعبين.
- تشمل الرسوم البيانية في صفحتي السجل واللاعبين كل النتائج المطابقة لعوامل التصفية فور فتح الصفحة دون الحاجة إلى التمرير.
- إذا كنت تشارك في لوحة الصدارة، يحمّل المتتبع بيانات الأوضاع الثلاثة وملفات جميع اللاعبين مسبقًا في الخلفية.
- عند إلغاء استعادة التثبيت، يبقى اتصالك بحساب Steam قائمًا.
- تظل أزرار الموافقة على المشاركة في الترتيب، ومنها «نعم، أسمح»، ظاهرة عند التمرير أو ظهور رسالة. على الشاشات الصغيرة تُطوى لوحة الملف الشخصي دون تغيير تفضيلاتك.
- إذا كانت النسخة المحلية من ملف حفظ الشخصية مفقودة أو قديمة، يحاول المتتبّع قراءة الملف مجددًا. وإذا حفظت اللعبة تقدمك أثناء التأكيد، فعليك التأكيد مرة أخرى.
- عند تعذّر منح الإذن، يوضّح المتتبّع السبب ويقترح إعادة المحاولة أو تحديث القائمة أو اختيار شخصية. إذا تطابقت عدة شخصيات، فالاختيار لك.
- ترشدك دعوة الانضمام إلى الترتيب لاختيار الشخصية. إذا توقفت في منتصف العملية، افتح «شروط الترتيب» للمتابعة دون منح الإذن للشخصية نفسها مجددًا.
- يستمر التتبّع عند فتح النافذة أو رفض المشاركة. لمنح الإذن، انتظر انتهاء القتال ثم اطلب إيقاف التتبّع. إذا بدأ قتال في هذه الأثناء، يستمر التتبّع.
- يمكن للمشاركين مراجعة الشروط وتأكيد إرسال النتائج دون إعادة تفعيل مشاركة اللغة.
- يسري الرفض على الشخصية المحددة. من «جميع الشخصيات» يمكنك إنهاء مشاركة الجميع واختيار الاحتفاظ بالبيانات المنشورة أو إزالتها.
- يعرض تقرير التشخيص المحلي الجديد الموافقة المسجّلة للشخصية وحالة ملف الحفظ كلًّا على حدة. ويبيّن أيضًا ما يمنع المشاركة وآخر حالة مزامنة معروفة. عند نسخ التقرير من نافذة الموافقة، يظهر أيضًا ما إذا تغيّرت الشخصية وما إذا كان التأكيد متاحًا وآخر رمز خطأ إن وُجد.
- في إعدادات الترتيب أو نافذة الموافقة، انقر على «نسخ تقرير التشخيص» ثم اضغط على Ctrl+V في Steam. إذا مُنع النسخ، يكون النص محددًا مسبقًا لتنسخه باستخدام Ctrl+C.
- يمكنك مراجعة التقرير قبل مشاركته. لا يتضمن أسماء اللاعبين أو معرّفات Steam أو رموز الوصول أو مسارات الملفات. لا يُرسَل شيء تلقائيًا.
- توضح الأسئلة الشائعة ترتيب منح الإذن للشخصية وقبول الشروط وتسجيل الدخول إلى Steam، وأين يمكنك نسخ تقرير التشخيص.
- في نسخة التطوير، يظهر التحذير بشكل صحيح عند تعذّر نقل البيانات من تثبيت محلي قديم، ويظل التشخيص متاحًا.
- يفتح دليل البدء مباشرةً شاشة اختيار الشخصية والملف الشخصي وإعدادات الترتيب.
- اضغط على Esc لإغلاق اختيار الشخصية أثناء قراءة ملف الحفظ. تظل النافذة مغلقة بعد اكتمال القراءة.
- يمكنك التنقل في القائمة المدمجة باستخدام Tab وEnter ومفتاح المسافة. أصبح اختيار فئات اللاعبين أسهل.
- يمكنك إعادة المحاولة إذا تعذّر بدء التشغيل. لم تعد معاينة الإشعار غير المكتملة تعيق التحميل.
- يستمر التتبّع عند تحديث الصفحة. إذا تعذّر حفظ إعداد التشغيل التلقائي، يظهر آخر اختيار مؤكد مع رسالة الخطأ.
- بعد انقطاع الاتصال المحلي، يستأنف السجل من آخر حدث تم استلامه ويتجاهل الردود المتأخرة من الجلسة السابقة.
- يعيد مشغّل Windows محاولة قراءة ملف الحالة إذا تعذّر الوصول إليه مؤقتًا.
- أصبح التقاط الإطار الأول لنافذة ثابتة في Windows أكثر موثوقية. إذا ظل المشهد ثابتًا، يمكن للمتتبّع الانتظار حتى 15 ثانية قبل إعادة تشغيل الالتقاط.
- في الوضع التلقائي، يستبعد المتتبّع الإطارات السوداء من الالتقاط الاحتياطي قبل قراءة النص. ولم تعد الانتقالات التدريجية إلى السواد تؤدي إلى تنبيه خاطئ بأن اللعبة مخفية.
- يعيد المتتبّع تشغيل الالتقاط بسرعة أكبر إذا توقّف عن الاستجابة مع استمرار الحركة في اللعبة، أو بقيت الصورة الملتقطة سوداء لثانية واحدة مع بقاء اللعبة ظاهرة.
- بعد فشل الالتقاط، يتحقق المتتبّع مجددًا من نافذة اللعبة وأي واجهة متراكبة قبل اللجوء إلى التقاط الشاشة الاحتياطي لتجنّب تحليل الشاشة الخطأ.
- إذا تعذّر العثور على لقطة شاشة أو طال تحميل الصفحة التالية، يمكنك إعادة المحاولة دون إغلاق الواجهة أو فقدان اللقطات المعروضة.
- يتجنب المعرض تكرار الصور عند التحميل. تستهلك اللقطات المباشرة ذاكرة أقل مع الاحتفاظ بالصور المحفوظة.
<!-- /release-notes-lang:ar -->

</details>

<details>
<summary>Nederlands (nl)</summary>

<!-- release-notes-lang:nl -->
- Nieuwe grafieken tonen je resultaten bij de statistieken, de personagekeuze en in spelersprofielen.
- De grafieken in Geschiedenis en Spelers bevatten meteen alle gefilterde resultaten, zonder dat je hoeft te scrollen.
- Als je meedoet aan de ranglijst, laadt de tracker alle drie de speltypen en alle spelersprofielen op de achtergrond vooraf.
- Als je het herstellen van een installatie annuleert, blijf je verbonden met Steam.
- De knoppen voor deelname aan de ranglijst, waaronder ‘Ja, toestaan’, blijven zichtbaar tijdens het scrollen en bij meldingen. Op kleine schermen klapt het profielpaneel in zonder je voorkeur te wijzigen.
- Als de lokale kopie van het opgeslagen spel van je personage ontbreekt of verouderd is, probeert de tracker het bestand opnieuw te lezen. Slaat het spel tijdens de bevestiging op, dan moet je opnieuw bevestigen.
- Als je geen toestemming kunt geven, legt de tracker uit waarom. Je kunt het opnieuw proberen, de lijst vernieuwen of een personage kiezen. Bij meerdere overeenkomsten kies je zelf.
- De uitnodiging voor de ranglijst helpt je een personage te kiezen. Via ‘Leaderboard-voorwaarden’ ga je verder zonder hetzelfde personage opnieuw toestemming te geven.
- Het volgen gaat door als je het venster opent of deelname weigert. Wil je toestemming geven, wacht dan tot het gevecht voorbij is en vraag om te stoppen. Begint intussen een gevecht, dan blijft het volgen actief.
- Deelnemers kunnen de voorwaarden nalezen en het versturen van resultaten bevestigen zonder hun taal opnieuw te delen.
- Weigeren geldt voor het gekozen personage. Onder ‘Alle personages’ kun je deelname helemaal stoppen en gepubliceerde gegevens behouden of verwijderen.
- Het nieuwe lokale diagnoserapport toont de vastgelegde toestemming per personage en de status van het opslagbestand afzonderlijk. Je ziet ook wat deelname verhindert en de laatst bekende synchronisatiestatus. De kopie uit het toestemmingsvenster vermeldt ook of je van personage bent gewisseld, of je kunt bevestigen en wat de eventuele laatste foutcode is.
- Klik in de ranglijstinstellingen of het toestemmingsvenster op ‘Diagnose kopiëren’ en druk in Steam op Ctrl+V. Als kopiëren is geblokkeerd, is de tekst al geselecteerd voor Ctrl+C.
- Je kunt het rapport vóór het delen bekijken. Het bevat geen spelersnamen, Steam-ID’s, tokens of bestandspaden. Er wordt niets automatisch verstuurd.
- De veelgestelde vragen beschrijven de stappen voor toestemming, de voorwaarden en aanmelden bij Steam, en laten zien waar je de diagnose kopieert.
- Als de migratie van een oudere lokale installatie in de ontwikkelversie vastloopt, verschijnt de waarschuwing nu correct en blijft de diagnose beschikbaar.
- De startgids opent direct de personagekeuze, je profiel en de instellingen van de ranglijst.
- Met Esc sluit je de personagekeuze tijdens het lezen van de opgeslagen game. Het venster blijft daarna dicht.
- Bedien het compacte menu met Tab, Enter en de spatiebalk. Spelerscategorieën zijn makkelijker te selecteren.
- Mislukt het opstarten, dan kun je het opnieuw proberen. Een onvolledig meldingsvoorbeeld blokkeert het laden niet meer.
- Bij verversen blijft het volgen actief. Mislukt het opslaan van de automatische start, dan zie je de foutmelding en de laatst bevestigde keuze.
- Na een lokale storing gaat het logboek verder vanaf de laatst ontvangen gebeurtenis. Late reacties uit de vorige sessie worden genegeerd.
- De Windows-starter probeert het statusbestand opnieuw te lezen als het even niet toegankelijk is.
- Windows legt het eerste beeld van een stilstaand venster betrouwbaarder vast. Als de scène niet verandert, kan de tracker tot 15 seconden wachten voordat de opname opnieuw start.
- In de automatische modus slaat de tracker zwarte beelden van de reserveopname over vóór de tekstherkenning. Overgangen naar zwart geven geen valse melding meer dat het spel verborgen is.
- De tracker herstart de opname sneller als deze niet meer reageert terwijl het spel beweegt, of een seconde zwart blijft terwijl het spel zichtbaar is.
- Na een opnamefout controleert de tracker het spelvenster en eventuele overlays opnieuw voordat hij overschakelt op schermopname. Zo voorkomt hij dat hij het verkeerde scherm uitleest.
- Ontbreekt een screenshot of duurt de volgende pagina te lang, probeer het dan opnieuw. Het venster en de geladen afbeeldingen blijven zichtbaar.
- De galerij voorkomt dubbele afbeeldingen bij het laden. Livebeelden gebruiken minder geheugen en opgeslagen beelden blijven bewaard.
<!-- /release-notes-lang:nl -->

</details>

<details>
<summary>Türkçe (tr)</summary>

<!-- release-notes-lang:tr -->
- İstatistikler, karakter seçimi ve oyuncu profillerindeki yeni grafikler sonuçlarınızı gösterir.
- Geçmiş ve Oyuncular sayfalarındaki grafikler, sayfayı kaydırmanıza gerek kalmadan filtreye uyan tüm sonuçları anında gösterir.
- Sıralamaya katılıyorsanız takip aracı üç modu ve tüm oyuncu profillerini arka planda önceden yükler.
- Kurulumu geri yüklemeyi iptal ettiğinizde Steam bağlantınız korunur.
- Sıralamaya katılım penceresindeki “Evet, izin ver” dahil tüm seçenekler, metni kaydırdığınızda veya bir mesaj belirdiğinde görünür kalır. Küçük ekranlarda profil paneli tercihiniz değişmeden kapanır.
- Karakterin kayıt dosyasının yerel kopyası eksik veya güncel değilse takip aracı dosyayı yeniden okumayı dener. Onay sırasında oyun kaydedilirse tekrar onay vermeniz gerekir.
- İzin veremediğinizde nedeni açıklanır. Duruma göre tekrar deneyebilir, listeyi yenileyebilir veya karakter seçebilirsiniz. Birden fazla eşleşme varsa kararı siz verirsiniz.
- Sıralama daveti karakter seçiminde size yol gösterir. Yarıda bırakırsanız “Skor tablosu şartları” üzerinden aynı karakteri tekrar onaylamadan devam edebilirsiniz.
- Pencereyi açtığınızda veya katılımı reddettiğinizde takip sürer. İzin vermek için dövüşün bitmesini bekleyip takibi durdurmayı seçin. Bu arada bir dövüş başlarsa takip devam eder.
- Katılımcılar dil paylaşımını yeniden açmadan şartları inceleyip sonuçların gönderilmesini onaylayabilir.
- Ret yalnızca seçili karakter için geçerlidir. “Tüm karakterler” altında katılımı tamamen sonlandırıp yayımlanan verileri saklamayı veya kaldırmayı seçebilirsiniz.
- Yeni yerel tanılama raporu, karakter için kaydedilen izni ve oyun kaydının durumunu ayrı ayrı gösterir. Katılımı engelleyen durumlar ve bilinen son eşitleme durumu da raporda yer alır. İzin penceresinden kopyalanan raporda karakterin değişip değişmediği, onay verilip verilemediği ve varsa son hata kodu da bulunur.
- Sıralama ayarlarında veya izin penceresinde “Tanılama raporunu kopyala” düğmesine tıklayın, ardından Steam’de Ctrl+V tuşlarına basın. Kopyalama engellenirse metin Ctrl+C için seçili olur.
- Paylaşmadan önce raporu inceleyebilirsiniz. Rapor oyuncu adı, Steam kimliği, erişim belirteci veya dosya yolu içermez. Hiçbir şey otomatik olarak gönderilmez.
- Sık sorulan sorular, karaktere izin verme, şartları kabul etme ve Steam’e giriş sırasını ve tanılama raporunu nereden kopyalayacağınızı açıklar.
- Geliştirme sürümünde eski bir yerel kurulumdan veri aktarımı engellendiğinde uyarı doğru görüntülenir ve tanılama kullanılabilir durumda kalır.
- Başlangıç kılavuzu karakter seçimini, profili ve sıralama ayarlarını doğrudan açar.
- Kayıt okunurken karakter seçimini Esc ile kapatabilirsiniz. Okuma bitince pencere kapalı kalır.
- Kompakt menüde Tab, Enter ve Boşluk tuşlarını kullanabilirsiniz. Oyuncu kategorilerini seçmek de kolaylaştı.
- Başlatma başarısız olursa yeniden deneyebilirsiniz. Eksik bildirim önizlemesi artık yüklemeyi engellemez.
- Sayfayı yenilediğinizde takip sürer. Otomatik başlatma ayarı kaydedilemezse son onaylanan seçimle birlikte hata mesajı gösterilir.
- Yerel kesintiden sonra günlük son alınan olaydan devam eder. Önceki oturumdan gecikmeli gelen yanıtlar yok sayılır.
- Windows başlatıcısı geçici olarak erişilemeyen durum dosyasını yeniden okumayı dener.
- Windows artık sabit bir pencerenin ilk karesini daha güvenilir biçimde yakalar. Sahne değişmezse takip aracı yakalamayı yeniden başlatmadan önce 15 saniyeye kadar bekleyebilir.
- Otomatik modda yedek yöntemle yakalanan siyah kareler metin tanımadan önce elenir. Ekranın karardığı geçişlerde artık oyunun gizlendiğine dair yanlış uyarı verilmez.
- Oyun hareketliyken yakalama yanıt vermezse veya oyun görünürken görüntü bir saniye boyunca siyah kalırsa yakalama daha hızlı yeniden başlatılır.
- Yakalama hatasından sonra yanlış ekranın okunmasını önlemek için yedek ekran yakalama yöntemine geçmeden önce oyun penceresi ve varsa ekran katmanları yeniden kontrol edilir.
- Bir görüntü eksikse veya sonraki sayfa zaman aşımına uğrarsa arayüzü kapatmadan ve görünen ekran görüntülerini kaybetmeden yeniden deneyebilirsiniz.
- Galeri yüklenirken yinelenen görüntüler önlenir. Canlı görüntüler daha az bellek kullanır ve kaydedilen görüntüler korunur.
<!-- /release-notes-lang:tr -->

</details>

<details>
<summary>Українська (uk)</summary>

<!-- release-notes-lang:uk -->
- Нові графіки показують результати в статистиці, під час вибору персонажа та в профілях гравців.
- Графіки в історії та списку гравців одразу враховують усі результати за вибраними фільтрами. Гортати сторінку не потрібно.
- Якщо ви берете участь у рейтингу, трекер заздалегідь завантажує у фоновому режимі дані трьох режимів і профілі всіх гравців.
- Після скасування відновлення інсталяції з’єднання зі Steam зберігається.
- Кнопки згоди на участь у рейтингу, зокрема «Так, дозволити», залишаються видимими під час прокручування та появи повідомлень. На малих екранах панель профілю згортається без зміни ваших налаштувань.
- Якщо локальна копія збереження персонажа відсутня або застаріла, трекер намагається знову прочитати збереження. Якщо гра зберігає прогрес під час підтвердження, потрібно підтвердити вибір ще раз.
- Якщо надати згоду не вдається, трекер пояснює причину й пропонує повторити спробу, оновити список або вибрати персонажа. Якщо збігів кілька, ви обираєте самі.
- Запрошення до рейтингу допоможе вибрати персонажа. У розділі «Умови таблиці лідерів» можна продовжити реєстрацію без повторної згоди для того ж персонажа.
- Відкриття вікна й відмова не зупиняють відстеження. Щоб дати згоду, дочекайтеся кінця бою та виберіть зупинку. Якщо за цей час почнеться бій, відстеження триватиме.
- Учасники можуть переглянути умови й підтвердити надсилання результатів без повторного ввімкнення передачі даних про мову.
- Відмова стосується вибраного персонажа. У розділі «Усі персонажі» можна припинити участь усіх персонажів та зберегти або видалити опубліковані дані.
- Новий локальний звіт окремо показує записану згоду для персонажа та стан збереження гри. У ньому також зазначено перешкоди для участі й останній відомий стан синхронізації. Копія з вікна згоди також показує, чи змінився персонаж, чи доступне підтвердження та який код мала остання помилка, якщо вона виникла.
- У налаштуваннях рейтингу або вікні згоди натисніть «Скопіювати звіт», а потім Ctrl+V у Steam. Якщо копіювання заблоковано, текст уже виділено для Ctrl+C.
- Звіт можна переглянути перед надсиланням. Він не містить імен гравців, ідентифікаторів Steam, токенів або шляхів до файлів. Нічого не надсилається автоматично.
- У довідці вказано, у якому порядку дозволити участь персонажа, прийняти умови й увійти в Steam, а також де скопіювати діагностичний звіт.
- У версії для розробки за блокування перенесення даних зі старої локальної інсталяції попередження відображається коректно, а діагностика залишається доступною.
- Вступний посібник відкриває вибір персонажа, профіль і налаштування рейтингу.
- Натисніть Esc, щоб закрити вибір персонажа під час читання збереження. Після читання вікно залишиться закритим.
- У компактному меню працюють Tab, Enter і пробіл. Категорії гравців стало легше вибирати.
- Після невдалого запуску можна спробувати ще раз. Неповне зображення сповіщення більше не блокує завантаження.
- Оновлення сторінки зберігає відстеження активним. Якщо налаштування автозапуску не вдалося зберегти, видно повідомлення про помилку й останній підтверджений вибір.
- Після локального збою журнал продовжує запис від останньої отриманої події. Запізнілі відповіді з попереднього сеансу ігноруються.
- Засіб запуску Windows повторює читання файлу стану, якщо той тимчасово недоступний.
- Під час захоплення вікна у Windows перший кадр нерухомої сцени втрачається рідше. Якщо сцена не змінюється, трекер може зачекати до 15 секунд перед перезапуском захоплення.
- В автоматичному режимі трекер відкидає чорні кадри резервного захоплення перед розпізнаванням тексту. Затемнення більше не спричиняють хибних сповіщень про приховану гру.
- Трекер швидше перезапускає захоплення, якщо воно перестає реагувати під час руху в грі або кадр залишається чорним протягом секунди, хоча гру видно.
- Після збою трекер повторно перевіряє вікно гри та наявність оверлеїв перед переходом до резервного захоплення екрана, щоб не аналізувати інший екран.
- Якщо бракує знімка або наступна сторінка довго не відповідає, можна повторити спробу, не закриваючи інтерфейс і не втрачаючи видимих знімків.
- Галерея уникає дублікатів під час завантаження. Поточні знімки займають менше пам’яті, а збережені зображення залишаються на місці.
<!-- /release-notes-lang:uk -->

</details>

<details>
<summary>Čeština (cs)</summary>

<!-- release-notes-lang:cs -->
- Nové grafy zobrazují výsledky ve statistikách, při výběru postavy i v profilech hráčů.
- Grafy v historii a seznamu hráčů ihned zahrnují všechny výsledky odpovídající filtrům, aniž byste museli stránku posouvat.
- Pokud se účastníte žebříčku, tracker předem načte na pozadí všechny tři režimy a profily všech hráčů.
- Když zrušíte obnovení instalace, připojení ke službě Steam zůstane aktivní.
- Tlačítka souhlasu s účastí v žebříčku včetně „Ano, povolit“ zůstávají viditelná při posouvání textu i při zobrazení zprávy. Na malých obrazovkách se panel profilu sbalí beze změny nastavení.
- Pokud místní kopie uložené hry pro danou postavu chybí nebo je zastaralá, tracker se ji pokusí načíst znovu. Pokud se hra během potvrzování uloží, je nutné volbu znovu potvrdit.
- Když souhlas nelze udělit, tracker vysvětlí důvod a nabídne opakování, obnovení seznamu nebo výběr postavy. Při více shodách rozhodujete vy.
- Pozvánka do žebříčku vás provede výběrem postavy. V části „Podmínky žebříčku“ můžete pokračovat bez opětovného udělení souhlasu pro stejnou postavu.
- Otevření okna ani odmítnutí nezastaví sledování. Pro udělení souhlasu počkejte na konec boje a požádejte o zastavení. Pokud mezitím začne boj, sledování pokračuje.
- Účastníci si mohou znovu přečíst podmínky a potvrdit odesílání výsledků bez opětovného zapnutí sdílení jazyka.
- Odmítnutí platí pro vybranou postavu. V části „Všechny postavy“ můžete ukončit účast všech postav a rozhodnout, zda zveřejněná data ponechat, nebo odstranit.
- Nová místní diagnostika zobrazuje zvlášť uložený souhlas pro postavu a stav uložené hry. Uvádí také překážky účasti a poslední známý stav synchronizace. Kopie z okna souhlasu navíc uvádí, zda se postava změnila, zda lze volbu potvrdit a případný poslední chybový kód.
- V nastavení žebříčku nebo v okně souhlasu klikněte na „Kopírovat diagnostiku“ a ve službě Steam stiskněte Ctrl+V. Pokud je kopírování blokováno, text už je vybraný pro Ctrl+C.
- Zprávu si můžete před sdílením prohlédnout. Neobsahuje jména hráčů, ID služby Steam, tokeny ani cesty k souborům. Nic se neodesílá automaticky.
- Časté dotazy vysvětlují pořadí souhlasu pro postavu, přijetí podmínek a přihlášení ke službě Steam i to, kde zkopírovat diagnostiku.
- Ve vývojové verzi se při zablokování migrace ze starší místní instalace správně zobrazí varování a diagnostika zůstane dostupná.
- Úvodní průvodce otevře přímo výběr postavy, profil a nastavení žebříčku.
- Klávesou Esc zavřete výběr postavy i během čtení uložené hry. Okno se po načtení znovu neotevře.
- Kompaktní nabídku lze ovládat pomocí Tab, Enter a mezerníku. Kategorie hráčů se snáze vybírají.
- Nezdařený start lze zopakovat. Neúplný náhled oznámení už neblokuje načítání.
- Obnovení stránky zachová aktivní sledování. Při chybě ukládání automatického spuštění zůstane vedle chybové zprávy poslední potvrzená volba.
- Po místním výpadku deník naváže na poslední přijatou událost. Opožděné odpovědi z minulé relace se ignorují.
- Spouštěč pro Windows zopakuje čtení dočasně nedostupného souboru se stavem.
- Snímání ve Windows spolehlivěji zachytí první snímek nehybného okna. Pokud se scéna nemění, může tracker před restartem snímání počkat až 15 sekund.
- V automatickém režimu tracker před rozpoznáním textu vyřadí černé snímky ze záložního snímání. Přechody do černé už nevyvolávají falešná upozornění na skrytou hru.
- Tracker rychleji obnoví snímání, pokud přestane reagovat při pohybu ve hře nebo pokud je snímek celou sekundu černý, i když je hra vidět.
- Po chybě tracker před použitím záložního snímání obrazovky znovu zkontroluje okno hry a překryvné vrstvy, aby nevyhodnotil nesprávnou obrazovku.
- Chybí-li snímek nebo načítání další stránky trvá příliš dlouho, můžete to zkusit znovu bez zavření rozhraní či ztráty zobrazených snímků.
- Galerie při načítání vynechá duplicity. Živé snímky zabírají méně paměti a uložené obrázky zůstávají zachovány.
<!-- /release-notes-lang:cs -->

</details>

<details>
<summary>Română (ro)</summary>

<!-- release-notes-lang:ro -->
- Grafice noi arată rezultatele în statistici, la alegerea personajului și în profilurile jucătorilor.
- În Istoric și Jucători, graficele includ toate rezultatele filtrate imediat ce deschizi pagina, fără să derulezi.
- Dacă participi la clasament, aplicația încarcă în avans, în fundal, cele trei moduri și profilurile tuturor jucătorilor.
- Dacă anulezi recuperarea unei instalări, conexiunea la Steam rămâne activă.
- Butoanele pentru participarea la clasament, inclusiv „Da, permite”, rămân vizibile când derulezi sau apare un mesaj. Pe ecranele mici, panoul profilului se restrânge fără a-ți schimba preferința.
- Dacă lipsește copia locală a salvării personajului sau este învechită, trackerul încearcă să citească din nou salvarea. Dacă jocul salvează în timpul confirmării, trebuie să confirmi din nou.
- Când nu poți acorda permisiunea, trackerul explică motivul și îți propune să reîncerci, să actualizezi lista sau să alegi un personaj. Dacă există mai multe potriviri, tu alegi.
- Invitația în clasament te îndrumă să alegi personajul. Poți relua înscrierea din „Termeni clasament” fără să autorizezi din nou același personaj.
- Urmărirea continuă când deschizi fereastra sau refuzi participarea. Pentru a da acordul, așteaptă sfârșitul luptei și cere oprirea urmăririi. Dacă între timp începe o luptă, urmărirea continuă.
- Participanții pot reciti condițiile și confirma trimiterea rezultatelor fără să reactiveze partajarea limbii.
- Refuzul se aplică personajului ales. Din „Toate personajele” poți opri participarea tuturor și poți alege să păstrezi sau să elimini datele publicate.
- Noul raport local de diagnostic afișează separat acordul înregistrat pentru personaj și starea salvării. Arată și ce împiedică participarea, precum și ultima stare cunoscută a sincronizării. Copia din fereastra de autorizare arată și dacă personajul s-a schimbat, dacă poți confirma și ultimul cod de eroare, dacă există.
- În setările clasamentului sau în fereastra de autorizare, apasă „Copiază diagnosticul”, apoi Ctrl+V în Steam. Dacă este blocată copierea, textul este deja selectat pentru Ctrl+C.
- Poți consulta raportul înainte de a-l distribui. Nu conține nume de jucători, ID-uri Steam, tokenuri sau căi de fișiere. Nimic nu se trimite automat.
- Întrebările frecvente explică ordinea autorizării personajului, acceptării condițiilor și conectării la Steam, precum și unde poți copia diagnosticul.
- În versiunea de dezvoltare, dacă migrarea unei instalări locale mai vechi este blocată, avertismentul apare corect și diagnosticul rămâne disponibil.
- Ghidul introductiv deschide direct selecția personajului, profilul și setările clasamentului.
- Poți închide selecția personajului cu Esc în timpul citirii salvării. Fereastra rămâne închisă la final.
- Navighează prin meniul compact cu Tab, Enter și Spațiu. Categoriile de jucători sunt mai ușor de selectat.
- Dacă pornirea eșuează, poți încerca din nou. O previzualizare incompletă a notificării nu mai blochează încărcarea.
- Reîncărcarea paginii menține urmărirea activă. Dacă setarea de pornire automată nu se salvează, apare eroarea alături de ultima alegere confirmată.
- După o întrerupere locală, jurnalul continuă de la ultimul eveniment primit. Răspunsurile întârziate din sesiunea anterioară sunt ignorate.
- Lansatorul Windows reîncearcă să citească fișierul de stare dacă acesta este temporar inaccesibil.
- Captura din Windows surprinde mai fiabil primul cadru al unei ferestre statice. Dacă scena nu se schimbă, trackerul poate aștepta până la 15 secunde înainte de a reporni captura.
- În modul automat, trackerul elimină cadrele negre din captura de rezervă înainte de recunoașterea textului. Tranzițiile spre negru nu mai declanșează alerte false că jocul este ascuns.
- Trackerul repornește captura mai repede dacă aceasta nu mai răspunde când jocul este în mișcare sau dacă imaginea rămâne neagră o secundă deși jocul este vizibil.
- După o eroare de captură, trackerul verifică din nou fereastra jocului și eventualele suprapuneri înainte de a folosi captura de ecran de rezervă, pentru a evita analizarea altui ecran.
- Dacă lipsește o captură sau pagina următoare întârzie, poți reîncerca fără a închide interfața sau a pierde capturile afișate.
- Galeria evită duplicatele la încărcare. Capturile în direct folosesc mai puțină memorie și imaginile salvate se păstrează.
<!-- /release-notes-lang:ro -->

</details>

<details>
<summary>Magyar (hu)</summary>

<!-- release-notes-lang:hu -->
- Új grafikonok mutatják az eredményeket a statisztikáknál, a karakterválasztásnál és a játékosprofilokon.
- Az Előzmények és a Játékosok grafikonjai megnyitáskor az összes szűrt eredményt tartalmazzák, görgetés nélkül.
- Ha részt veszel a ranglistán, a követő a háttérben előre betölti mindhárom módot és az összes játékos profilját.
- A telepítés helyreállításának megszakításakor a Steam-kapcsolat aktív marad.
- A ranglistás részvétel jóváhagyására szolgáló gombok, köztük az „Igen, engedélyezem” gomb, görgetéskor és üzenetek megjelenésekor is láthatók maradnak. Kis képernyőn a profilpanel a beállítás módosítása nélkül összecsukódik.
- Ha a karakter mentésének helyi másolata hiányzik vagy elavult, a követő megpróbálja újra beolvasni a mentést. Ha a játék megerősítés közben ment, ismét meg kell erősítened a döntésed.
- Ha nem tudsz engedélyt adni, a követő jelzi az okát. Újra próbálkozhatsz, frissítheted a listát vagy kiválaszthatsz egy karaktert. Több találat esetén te döntesz.
- A ranglistás meghívó segít karaktert választani. A „Ranglista feltételei” alatt ugyanazon karakter újbóli jóváhagyása nélkül folytathatod a jelentkezést.
- Az ablak megnyitásakor vagy elutasításkor a követés folytatódik. Az engedélyezéshez várd meg a harc végét, majd kérd a követés leállítását. Ha közben harc kezdődik, a követés aktív marad.
- A résztvevők újra elolvashatják a feltételeket, és a nyelv megosztásának újbóli bekapcsolása nélkül engedélyezhetik az eredmények küldését.
- Az elutasítás a kiválasztott karakterre vonatkozik. Az „Összes karakter” alatt mindenki részvételét leállíthatod, és dönthetsz a közzétett adatok megtartásáról vagy eltávolításáról.
- Az új helyi diagnosztikai jelentés külön mutatja a karakterhez rögzített hozzájárulást és a játékmentés állapotát. A részvétel akadályait és a szinkronizálás legutóbbi ismert állapotát is láthatod. A jóváhagyási ablakból másolt jelentés azt is jelzi, hogy változott-e a karakter, lehet-e megerősíteni a választást, és mi volt az esetleges legutóbbi hibakód.
- A ranglista beállításaiban vagy az engedélykérő ablakban kattints a „Diagnosztika másolása” gombra, majd a Steamben nyomd meg a Ctrl+V billentyűket. Ha a másolás le van tiltva, a szöveg már ki van jelölve a Ctrl+C használatához.
- Megosztás előtt átnézheted a jelentést. Nem tartalmaz játékosneveket, Steam-azonosítókat, hozzáférési tokeneket vagy fájlútvonalakat. A program semmit sem küld el automatikusan.
- A GYIK leírja a karakter jóváhagyásának, a feltételek elfogadásának és a Steam-bejelentkezésnek a sorrendjét, és megmutatja, hol másolhatod ki a diagnosztikát.
- A fejlesztői verzióban a régebbi helyi telepítés adatainak átvitelekor fellépő akadály esetén már helyesen jelenik meg a figyelmeztetés, és a diagnosztika továbbra is elérhető.
- A kezdő útmutató közvetlenül megnyitja a karakterválasztót, a profilt és a ranglista beállításait.
- A mentés beolvasása közben az Esc billentyűvel bezárhatod a karakterválasztót. Az ablak utána is zárva marad.
- A kompakt menüt a Tab, az Enter és a szóköz vezérli. A játékoskategóriák is könnyebben kiválaszthatók.
- Sikertelen indítás után újra próbálkozhatsz. A hiányos értesítési előnézet már nem akadályozza a betöltést.
- Az oldal frissítésekor a követés folytatódik. Ha az automatikus indítás beállítása nem menthető, a hiba mellett az utolsó megerősített választás látszik.
- Helyi kimaradás után a napló az utolsó beérkezett eseménytől folytatódik. Az előző munkamenet késői válaszai kimaradnak.
- A Windows-indító újra megpróbálja beolvasni az átmenetileg elérhetetlen állapotfájlt.
- A Windows megbízhatóbban rögzíti az állóképet mutató ablak első képkockáját. Ha a jelenet nem változik, a követő akár 15 másodpercet is várhat a rögzítés újraindítása előtt.
- Automatikus módban a követő a szövegfelismerés előtt kiszűri a tartalék módszerrel rögzített fekete képkockákat. Az elsötétülő kép már nem vált ki téves figyelmeztetést a játék elrejtéséről.
- A rögzítés hamarabb újraindul, ha a játékban mozgás van, de a rögzítés nem válaszol, vagy ha a játék látható, de a rögzített kép egy másodpercig fekete marad.
- Hiba után a követő a tartalék képernyőrögzítés előtt újra ellenőrzi a játékablakot és az esetleges fedvényeket, hogy ne olvasson be másik képernyőt.
- Ha hiányzik egy kép vagy a következő oldal túl lassan töltődik be, újra próbálkozhatsz a felület bezárása nélkül. A már betöltött képek láthatók maradnak.
- A galéria kiszűri az ismétlődéseket betöltéskor. Az élő képek kevesebb memóriát használnak, a mentett képek megmaradnak.
<!-- /release-notes-lang:hu -->

</details>

<details>
<summary>Ελληνικά (el)</summary>

<!-- release-notes-lang:el -->
- Νέα γραφήματα δείχνουν τα αποτελέσματά σας στα στατιστικά, στην επιλογή χαρακτήρα και στα προφίλ παικτών.
- Τα γραφήματα στο ιστορικό και στη λίστα παικτών περιλαμβάνουν αμέσως όλα τα φιλτραρισμένα αποτελέσματα, χωρίς κύλιση.
- Αν συμμετέχετε στην κατάταξη, η εφαρμογή προφορτώνει στο παρασκήνιο και τις τρεις λειτουργίες και τα προφίλ όλων των παικτών.
- Αν ακυρώσετε την ανάκτηση μιας εγκατάστασης, η σύνδεση με το Steam παραμένει ενεργή.
- Τα κουμπιά συγκατάθεσης για συμμετοχή στην κατάταξη, μαζί με το «Ναι, επιτρέπω», παραμένουν ορατά κατά την κύλιση και όταν εμφανίζεται μήνυμα. Σε μικρές οθόνες το πλαίσιο προφίλ συμπτύσσεται χωρίς να αλλάξει η προτίμησή σας.
- Αν το τοπικό αντίγραφο της αποθήκευσης του χαρακτήρα λείπει ή είναι παλιό, η εφαρμογή προσπαθεί να διαβάσει ξανά το αρχείο. Αν το παιχνίδι αποθηκεύσει την πρόοδο κατά την επιβεβαίωση, χρειάζεται νέα επιβεβαίωση.
- Αν δεν μπορείτε να δώσετε άδεια, η εφαρμογή εξηγεί γιατί και προτείνει νέα προσπάθεια, ανανέωση της λίστας ή επιλογή χαρακτήρα. Αν υπάρχουν πολλές αντιστοιχίες, επιλέγετε εσείς.
- Η πρόσκληση στην κατάταξη σε καθοδηγεί στην επιλογή χαρακτήρα. Από την επιλογή «Όροι πίνακα κατάταξης» μπορείς να συνεχίσεις χωρίς νέα έγκριση για τον ίδιο χαρακτήρα.
- Το άνοιγμα του παραθύρου ή η άρνηση δεν σταματά την παρακολούθηση. Για να δώσεις άδεια, περίμενε να τελειώσει η μάχη και ζήτησε διακοπή. Αν στο μεταξύ αρχίσει μάχη, η παρακολούθηση συνεχίζεται.
- Οι συμμετέχοντες μπορούν να ξαναδούν τους όρους και να εγκρίνουν την αποστολή αποτελεσμάτων χωρίς να ενεργοποιήσουν ξανά την κοινοποίηση γλώσσας.
- Η άρνηση αφορά τον επιλεγμένο χαρακτήρα. Στην επιλογή «Όλοι οι χαρακτήρες» μπορείς να διακόψεις τη συμμετοχή όλων και να κρατήσεις ή να αφαιρέσεις τα δημοσιευμένα δεδομένα.
- Η νέα τοπική διαγνωστική αναφορά δείχνει χωριστά τη συγκατάθεση για τον χαρακτήρα και την κατάσταση της αποθήκευσης. Αναφέρει επίσης τι εμποδίζει τη συμμετοχή και την τελευταία γνωστή κατάσταση συγχρονισμού. Αν την αντιγράψετε από το παράθυρο συγκατάθεσης, περιλαμβάνει επίσης τυχόν αλλαγή χαρακτήρα, τη διαθεσιμότητα της επιβεβαίωσης και τον τελευταίο κωδικό σφάλματος, αν υπάρχει.
- Στις ρυθμίσεις κατάταξης ή στο παράθυρο συγκατάθεσης, πατήστε «Αντιγραφή διαγνωστικών» και μετά Ctrl+V στο Steam. Αν η αντιγραφή αποκλειστεί, το κείμενο είναι ήδη επιλεγμένο για Ctrl+C.
- Μπορείτε να ελέγξετε την αναφορά πριν την κοινοποιήσετε. Δεν περιλαμβάνει ονόματα παικτών, αναγνωριστικά Steam, διακριτικά πρόσβασης ή διαδρομές αρχείων. Τίποτα δεν αποστέλλεται αυτόματα.
- Οι συχνές ερωτήσεις εξηγούν τη σειρά έγκρισης χαρακτήρα, αποδοχής όρων και σύνδεσης στο Steam, καθώς και πού αντιγράφεις τα διαγνωστικά.
- Στην έκδοση ανάπτυξης, αν η μεταφορά από παλαιότερη τοπική εγκατάσταση μπλοκαριστεί, η προειδοποίηση εμφανίζεται σωστά και τα διαγνωστικά παραμένουν διαθέσιμα.
- Ο οδηγός εκκίνησης ανοίγει απευθείας την επιλογή χαρακτήρα, το προφίλ και τις ρυθμίσεις κατάταξης.
- Με το Esc κλείνεις την επιλογή χαρακτήρα κατά την ανάγνωση της αποθήκευσης. Το παράθυρο παραμένει κλειστό όταν ολοκληρωθεί η ανάγνωση.
- Χρησιμοποίησε Tab, Enter και διάστημα στο συμπαγές μενού. Οι κατηγορίες παικτών επιλέγονται πιο εύκολα.
- Αν η εκκίνηση αποτύχει, μπορείς να ξαναδοκιμάσεις. Η ελλιπής προεπισκόπηση ειδοποίησης δεν εμποδίζει πλέον τη φόρτωση.
- Η ανανέωση σελίδας διατηρεί ενεργή την παρακολούθηση. Αν δεν αποθηκευτεί η ρύθμιση αυτόματης εκκίνησης, η τελευταία επιβεβαιωμένη επιλογή εμφανίζεται μαζί με το σφάλμα.
- Μετά από τοπική διακοπή το αρχείο συμβάντων συνεχίζει από το τελευταίο συμβάν που έλαβε και αγνοεί καθυστερημένες απαντήσεις της προηγούμενης συνεδρίας.
- Το πρόγραμμα εκκίνησης των Windows ξαναδοκιμάζει να διαβάσει το αρχείο κατάστασης αν είναι προσωρινά μη διαθέσιμο.
- Η καταγραφή στα Windows αποτυπώνει πιο αξιόπιστα το πρώτο καρέ ενός στατικού παραθύρου. Αν η σκηνή δεν αλλάζει, η εφαρμογή μπορεί να περιμένει έως 15 δευτερόλεπτα πριν επανεκκινήσει την καταγραφή.
- Στην αυτόματη λειτουργία, τα μαύρα καρέ της εφεδρικής καταγραφής απορρίπτονται πριν από την αναγνώριση κειμένου. Οι μεταβάσεις σε μαύρη οθόνη δεν προκαλούν πλέον ψευδείς ειδοποιήσεις ότι το παιχνίδι είναι κρυμμένο.
- Η καταγραφή επανεκκινείται πιο γρήγορα αν δεν αποκρίνεται ενώ υπάρχει κίνηση στο παιχνίδι ή αν η εικόνα της παραμένει μαύρη για ένα δευτερόλεπτο ενώ το παιχνίδι είναι ορατό.
- Μετά από σφάλμα, η εφαρμογή ελέγχει ξανά το παράθυρο του παιχνιδιού και τυχόν επικαλύψεις πριν χρησιμοποιήσει την εφεδρική καταγραφή οθόνης, ώστε να μην αναλύσει λάθος οθόνη.
- Αν λείπει στιγμιότυπο ή αργεί η επόμενη σελίδα, μπορείς να ξαναδοκιμάσεις χωρίς να κλείσεις το παράθυρο ή να χάσεις τις ορατές εικόνες.
- Η συλλογή αποφεύγει τα διπλότυπα κατά τη φόρτωση. Οι ζωντανές λήψεις χρησιμοποιούν λιγότερη μνήμη και οι αποθηκευμένες εικόνες διατηρούνται.
<!-- /release-notes-lang:el -->

</details>

<details>
<summary>Svenska (sv)</summary>

<!-- release-notes-lang:sv -->
- Nya diagram visar resultaten i statistiken, när du väljer karaktär och i spelarprofilerna.
- Diagrammen i historiken och spelarlistan visar alla filtrerade resultat direkt när du öppnar sidan, utan att du behöver skrolla.
- Om du deltar i topplistan läser spåraren in alla tre spellägen och alla spelarprofiler i förväg i bakgrunden.
- Du förblir ansluten till Steam om du avbryter återställningen av en installation.
- Knapparna för samtycke till topplistan, även ”Ja, tillåt”, syns när du rullar i texten eller ett meddelande visas. På små skärmar fälls profilpanelen ihop utan att din inställning ändras.
- Om den lokala kopian av figurens sparfil saknas eller är för gammal försöker spåraren läsa in filen igen. Om spelet sparas medan du bekräftar behöver du bekräfta på nytt.
- Om du inte kan ge ditt samtycke får du veta varför. Du kan försöka igen, uppdatera listan eller välja en figur. Vid flera träffar väljer du själv.
- Inbjudan till topplistan hjälper dig att välja karaktär. Fortsätt via ”Topplistevillkor” utan att godkänna samma karaktär igen.
- Spårningen fortsätter om du öppnar rutan eller tackar nej. För att godkänna väntar du tills striden är över och begär sedan stopp. Börjar en strid under tiden fortsätter spårningen.
- Deltagare kan läsa villkoren igen och godkänna att resultat skickas utan att återaktivera språkdelning.
- Ett nej gäller den valda karaktären. Under ”Alla karaktärer” kan du avsluta allt deltagande och välja att behålla eller ta bort publicerade uppgifter.
- Den nya lokala diagnostikrapporten visar figurens registrerade samtycke och sparfilens status var för sig. Du ser även vad som hindrar deltagande och senast kända synkroniseringsstatus. Kopian från samtyckesfönstret visar även om figuren har ändrats, om du kan bekräfta och eventuell senaste felkod.
- Klicka på ”Kopiera diagnostik” i topplistans inställningar eller i samtyckesfönstret och tryck sedan på Ctrl+V i Steam. Om kopiering blockeras är texten redan markerad för Ctrl+C.
- Du kan granska rapporten innan du delar den. Den innehåller inga spelarnamn, Steam-ID:n, åtkomsttoken eller filsökvägar. Inget skickas automatiskt.
- Vanliga frågor visar i vilken ordning du godkänner karaktären, accepterar villkoren och loggar in på Steam samt var du kopierar diagnostiken.
- Om migreringen från en äldre lokal installation blockeras i utvecklingsversionen visas nu varningen korrekt och diagnostiken är fortfarande tillgänglig.
- Startguiden öppnar karaktärsval, profil och inställningar för topplistan direkt.
- Tryck på Esc för att stänga karaktärsvalet medan sparfilen läses. Fönstret förblir stängt efteråt.
- Använd Tab, Enter och mellanslag i den kompakta menyn. Det är också lättare att välja spelarkategorier.
- Om starten misslyckas kan du försöka igen. En ofullständig förhandsvisning av en avisering blockerar inte längre inläsningen.
- Spårningen fortsätter när sidan laddas om. Om inställningen för automatisk start inte kan sparas visas felet och det senast bekräftade valet.
- Efter ett lokalt avbrott fortsätter loggen från den senast mottagna händelsen. Sena svar från föregående session ignoreras.
- Startprogrammet för Windows läser statusfilen igen om den är tillfälligt otillgänglig.
- Windows fångar den första bilden av ett stillastående fönster mer tillförlitligt. Om scenen inte ändras kan spåraren vänta i upp till 15 sekunder innan bildinsamlingen startas om.
- I automatiskt läge sorteras svarta bilder från reservmetoden bort före textigenkänningen. Nedtoningar till svart ger inte längre falska varningar om att spelet är dolt.
- Bildinsamlingen startas om snabbare om den slutar svara när det är rörelse i spelet eller om bilden förblir svart i en sekund trots att spelet syns.
- Efter ett fel kontrollerar spåraren spelfönstret och eventuella överlägg igen innan den tar en skärmbild som reserv, så att fel skärm inte läses av.
- Om en skärmbild saknas eller nästa sida dröjer kan du försöka igen utan att stänga gränssnittet eller förlora bilderna som visas.
- Galleriet undviker dubbletter vid inläsning. Direktfångade bilder använder mindre minne och sparade bilder finns kvar.
<!-- /release-notes-lang:sv -->

</details>

<details>
<summary>Dansk (da)</summary>

<!-- release-notes-lang:da -->
- Nye diagrammer viser resultaterne i statistikken, ved valg af figur og i spillerprofilerne.
- Diagrammerne i historikken og spillerlisten medtager straks alle filtrerede resultater, uden at du skal rulle ned på siden.
- Hvis du deltager på ranglisten, indlæser trackeren alle tre spiltilstande og samtlige spillerprofiler på forhånd i baggrunden.
- Hvis du annullerer gendannelsen af en installation, bevarer du forbindelsen til Steam.
- Knapperne til samtykke på ranglisten, herunder »Ja, tillad«, forbliver synlige, når du ruller i teksten, eller der vises en besked. På små skærme foldes profilpanelet sammen uden at ændre din indstilling.
- Hvis den lokale kopi af figurens gemte spil mangler eller er forældet, forsøger trackeren at læse filen igen. Hvis spillet gemmes under bekræftelsen, skal du bekræfte igen.
- Hvis du ikke kan give samtykke, forklarer trackeren hvorfor og giver dig mulighed for at prøve igen, opdatere listen eller vælge en figur. Hvis flere figurer passer, vælger du selv.
- Invitationen til ranglisten hjælper dig med at vælge figur. Fortsæt via »Topresultatvilkår« uden at godkende den samme figur igen.
- Sporingen fortsætter, når du åbner vinduet eller takker nej. Vent med at bede om stop, til kampen er slut, hvis du vil give tilladelse. Begynder en kamp i mellemtiden, fortsætter sporingen.
- Deltagere kan læse vilkårene igen og godkende afsendelse af resultater uden at slå deling af sprog til igen.
- Et afslag gælder den valgte figur. Under »Alle figurer« kan du stoppe al deltagelse og vælge at beholde eller fjerne offentliggjorte data.
- Den nye lokale diagnoserapport viser figurens registrerede samtykke og status for det gemte spil hver for sig. Den viser også, hvad der hindrer deltagelse, og den senest kendte synkroniseringsstatus. Kopien fra samtykkevinduet viser også, om figuren er ændret, om du kan bekræfte, og den seneste fejlkode, hvis der er en.
- Klik på »Kopiér diagnosticering« i indstillingerne for ranglisten eller i samtykkevinduet, og tryk derefter på Ctrl+V i Steam. Hvis kopiering er blokeret, er teksten allerede markeret til Ctrl+C.
- Du kan gennemse rapporten, før du deler den. Den indeholder ingen spillernavne, Steam-id’er, adgangstokens eller filstier. Intet sendes automatisk.
- Ofte stillede spørgsmål forklarer rækkefølgen for godkendelse af figuren, accept af vilkår og login på Steam, og hvor du kan kopiere diagnosticeringen.
- I udviklingsversionen vises advarslen nu korrekt, hvis overførsel fra en ældre lokal installation blokeres, og diagnosticeringen er stadig tilgængelig.
- Startguiden åbner figurvalg, profil og indstillinger for ranglisten direkte.
- Tryk på Esc for at lukke figurvalget, mens det gemte spil læses. Vinduet forbliver lukket bagefter.
- Brug Tab, Enter og mellemrum i den kompakte menu. Det er nemmere at vælge spillerkategorier.
- Hvis opstarten mislykkes, kan du prøve igen. En ufuldstændig forhåndsvisning af en meddelelse blokerer ikke længere indlæsningen.
- Sporingen fortsætter, når du genindlæser siden. Hvis indstillingen for automatisk start ikke gemmes, vises fejlen og det senest bekræftede valg.
- Efter en lokal afbrydelse fortsætter loggen fra den senest modtagne hændelse. Forsinkede svar fra sidste session ignoreres.
- Startprogrammet til Windows prøver at læse statusfilen igen, hvis den kortvarigt er utilgængelig.
- Windows registrerer det første billede af et stillestående vindue mere pålideligt. Hvis scenen ikke ændrer sig, kan trackeren vente op til 15 sekunder, før den genstarter billedoptagelsen.
- I automatisk tilstand frasorteres sorte billeder fra reservemetoden før tekstgenkendelse. Nedtoninger til sort udløser ikke længere falske advarsler om, at spillet er skjult.
- Trackeren genstarter billedoptagelsen hurtigere, hvis den holder op med at svare, mens der er bevægelse i spillet, eller billedet forbliver sort i et sekund, selv om spillet er synligt.
- Efter en fejl kontrollerer trackeren spilvinduet og eventuelle overlays igen, før den bruger et skærmbillede som reserve, så den undgår at aflæse den forkerte skærm.
- Hvis et skærmbillede mangler eller næste side tager for lang tid, kan du prøve igen uden at lukke vinduet eller miste de viste billeder.
- Galleriet undgår dubletter ved indlæsning. Liveoptagelser bruger mindre hukommelse, og gemte billeder bevares.
<!-- /release-notes-lang:da -->

</details>

<details>
<summary>Norsk bokmål (nb)</summary>

<!-- release-notes-lang:nb -->
- Nye diagrammer viser resultatene i statistikken, ved valg av figur og i spillerprofilene.
- Diagrammene i historikken og spillerlisten viser alle filtrerte resultater med én gang, uten at du må rulle nedover siden.
- Hvis du deltar på ledertavlen, laster sporingsverktøyet inn alle tre spillmodusene og alle spillerprofilene på forhånd i bakgrunnen.
- Du forblir tilkoblet Steam hvis du avbryter gjenopprettingen av en installasjon.
- Knappene for samtykke til deltakelse på resultatlisten, inkludert «Ja, tillat», er synlige når du ruller i teksten eller får en melding. På små skjermer foldes profilpanelet sammen uten at innstillingen din endres.
- Hvis den lokale kopien av figurens lagringsfil mangler eller er utdatert, prøver sporingsverktøyet å lese filen på nytt. Hvis spillet lagres mens du bekrefter, må du bekrefte på nytt.
- Hvis du ikke kan gi samtykke, får du vite hvorfor. Du kan prøve igjen, oppdatere listen eller velge en figur. Hvis flere figurer passer, velger du selv.
- Invitasjonen til topplisten hjelper deg å velge figur. Fortsett via «Topplistevilkår» uten å godkjenne samme figur på nytt.
- Sporingen fortsetter når du åpner vinduet eller takker nei. For å gi tillatelse venter du til kampen er over og ber om stopp. Hvis en kamp starter i mellomtiden, fortsetter sporingen.
- Deltakere kan lese vilkårene på nytt og godkjenne innsending av resultater uten å slå på språkdeling igjen.
- Et avslag gjelder den valgte figuren. Under «Alle figurer» kan du avslutte all deltakelse og velge å beholde eller fjerne publiserte data.
- Den nye lokale diagnoserapporten viser registrert samtykke for figuren og status for lagringsfilen hver for seg. Den viser også hva som hindrer deltakelse og sist kjente synkroniseringsstatus. Kopien fra samtykkevinduet viser også om figuren er endret, om du kan bekrefte, og eventuell siste feilkode.
- Klikk på «Kopier diagnostikk» i innstillingene for resultatlisten eller i samtykkevinduet, og trykk deretter på Ctrl+V i Steam. Hvis kopiering er blokkert, er teksten allerede merket for Ctrl+C.
- Du kan lese rapporten før du deler den. Den inneholder ingen spillernavn, Steam-ID-er, tilgangstokener eller filbaner. Ingenting sendes automatisk.
- Vanlige spørsmål viser i hvilken rekkefølge du godkjenner figuren, godtar vilkårene og logger på Steam, og hvor du kopierer diagnostikken.
- I utviklingsversjonen vises advarselen nå riktig hvis overføring fra en eldre lokal installasjon blokkeres, og diagnostikken er fortsatt tilgjengelig.
- Startveiledningen åpner figurvalg, profil og innstillinger for topplisten direkte.
- Trykk på Esc for å lukke figurvalget mens lagringsfilen leses. Vinduet forblir lukket etterpå.
- Bruk Tab, Enter og mellomrom i den kompakte menyen. Det er enklere å velge spillerkategorier.
- Hvis oppstarten mislykkes, kan du prøve igjen. En ufullstendig forhåndsvisning av et varsel blokkerer ikke lenger innlastingen.
- Sporingen fortsetter når du laster siden på nytt. Hvis innstillingen for automatisk start ikke lagres, vises feilmeldingen og det sist bekreftede valget.
- Etter et lokalt avbrudd fortsetter loggen fra siste mottatte hendelse. Forsinkede svar fra forrige økt ignoreres.
- Startprogrammet for Windows prøver å lese statusfilen på nytt hvis den er midlertidig utilgjengelig.
- Windows fanger opp det første bildet av et stillestående vindu mer pålitelig. Hvis scenen ikke endres, kan sporingsverktøyet vente i opptil 15 sekunder før bildeopptaket startes på nytt.
- I automatisk modus fjernes svarte bilder fra reservemetoden før tekstgjenkjenningen. Nedtoning til svart gir ikke lenger falske varsler om at spillet er skjult.
- Bildeopptaket startes raskere på nytt hvis det slutter å svare mens det er bevegelse i spillet, eller bildet er svart i ett sekund selv om spillet er synlig.
- Etter en feil kontrolleres spillvinduet og eventuelle overlegg på nytt før et skjermbilde brukes som reserve, slik at feil skjerm ikke leses av.
- Hvis et skjermbilde mangler eller neste side tar for lang tid, kan du prøve på nytt uten å lukke vinduet eller miste bildene som vises.
- Galleriet unngår duplikater ved innlasting. Direkteopptak bruker mindre minne, og lagrede bilder beholdes.
<!-- /release-notes-lang:nb -->

</details>

<details>
<summary>Suomi (fi)</summary>

<!-- release-notes-lang:fi -->
- Uudet kaaviot näyttävät tulokset tilastoissa, hahmon valinnassa ja pelaajaprofiileissa.
- Historian ja pelaajaluettelon kaaviot sisältävät heti kaikki suodattimia vastaavat tulokset ilman sivun vierittämistä.
- Jos osallistut sijoitustaulukkoon, seurantaohjelma lataa kaikki kolme pelitilaa ja kaikkien pelaajien profiilit etukäteen taustalla.
- Jos peruutat asennuksen palauttamisen, Steam-yhteys säilyy.
- Tulostaulukkoon osallistumisen painikkeet, myös ”Kyllä, salli”, pysyvät näkyvissä vieritettäessä ja viestien ilmestyessä. Pienillä näytöillä profiilipaneeli sulkeutuu muuttamatta asetustasi.
- Jos hahmon pelitallennuksen paikallinen kopio puuttuu tai on vanhentunut, seurantaohjelma yrittää lukea tallennuksen uudelleen. Jos peli tallentaa vahvistuksen aikana, valinta on vahvistettava uudelleen.
- Jos et voi antaa lupaa, näet syyn ja voit yrittää uudelleen, päivittää luettelon tai valita hahmon. Jos vastaavia hahmoja on useita, valitset itse.
- Tulostaulukon kutsu opastaa hahmon valinnassa. Voit jatkaa kohdasta ”Tulostaulukon ehdot” hyväksymättä samaa hahmoa uudelleen.
- Ikkunan avaaminen tai osallistumisesta kieltäytyminen ei pysäytä seurantaa. Voit antaa luvan pyytämällä pysäytystä taistelun päätyttyä. Jos uusi taistelu ehtii alkaa, seuranta jatkuu.
- Osallistujat voivat lukea ehdot uudelleen ja hyväksyä tulosten lähettämisen ottamatta kielen jakamista uudelleen käyttöön.
- Kieltäytyminen koskee valittua hahmoa. Kohdassa ”Kaikki hahmot” voit lopettaa kaikkien osallistumisen ja päättää, säilytetäänkö vai poistetaanko julkaistut tiedot.
- Uusi paikallinen diagnostiikkaraportti näyttää hahmolle tallennetun suostumuksen ja pelitallennuksen tilan erikseen. Näet myös osallistumisen esteet ja viimeisimmän tiedossa olevan synkronointitilan. Suostumusikkunasta kopioitu raportti kertoo myös, onko hahmo vaihtunut, voiko valinnan vahvistaa ja mikä mahdollinen viimeisin virhekoodi oli.
- Valitse tulostaulukon asetuksissa tai suostumusikkunassa ”Kopioi diagnostiikkatiedot” ja paina Steamissa Ctrl+V. Jos kopiointi estyy, teksti on valmiiksi valittu Ctrl+C-näppäinyhdistelmää varten.
- Voit tarkistaa raportin ennen jakamista. Se ei sisällä pelaajanimiä, Steam-tunnuksia, käyttöoikeustunnuksia eikä tiedostopolkuja. Mitään ei lähetetä automaattisesti.
- Usein kysytyt kysymykset kertovat, missä järjestyksessä hyväksyt hahmon ja ehdot ja kirjaudut Steamiin sekä mistä voit kopioida diagnostiikkatiedot.
- Kehitysversiossa varoitus näkyy nyt oikein ja diagnostiikka pysyy käytettävissä, jos tietojen siirto vanhasta paikallisesta asennuksesta estyy.
- Aloitusopas avaa suoraan hahmon valinnan, profiilin ja tulostaulukon asetukset.
- Voit sulkea hahmon valinnan Esc-näppäimellä tallennuksen lukemisen aikana. Ikkuna pysyy sen jälkeen kiinni.
- Selaa tiivistä valikkoa sarkaimella, Enterillä ja välilyönnillä. Pelaajaluokat on helpompi valita.
- Jos käynnistys epäonnistuu, voit yrittää uudelleen. Puutteellinen ilmoituksen esikatselu ei enää estä lataamista.
- Seuranta jatkuu, kun päivität sivun. Jos automaattisen käynnistyksen asetusta ei voi tallentaa, näet virheen ja viimeksi vahvistetun valinnan.
- Paikallisen katkoksen jälkeen loki jatkuu viimeksi vastaanotetusta tapahtumasta. Edellisen istunnon myöhäiset vastaukset ohitetaan.
- Windows-käynnistin yrittää lukea tilatiedoston uudelleen, jos se on hetkellisesti poissa käytöstä.
- Windowsin kuvankaappaus tallentaa liikkumattoman ikkunan ensimmäisen kuvan luotettavammin. Jos näkymä ei muutu, ohjelma voi odottaa enintään 15 sekuntia ennen kaappauksen käynnistämistä uudelleen.
- Automaattitilassa varamenetelmän tuottamat mustat kuvat ohitetaan ennen tekstintunnistusta. Häivytykset mustaan eivät enää aiheuta virheellisiä ilmoituksia pelin piiloutumisesta.
- Kuvankaappaus käynnistyy uudelleen nopeammin, jos se lakkaa vastaamasta pelin liikkuessa tai kuva pysyy mustana sekunnin ajan, vaikka peli on näkyvissä.
- Virheen jälkeen ohjelma tarkistaa peli-ikkunan ja mahdolliset peittokuvat uudelleen ennen varakaappausta, jotta se ei lue väärää näyttöä.
- Jos kuva puuttuu tai seuraavan sivun lataus kestää liian kauan, voit yrittää uudelleen sulkematta ikkunaa ja menettämättä näkyviä kuvia.
- Galleria välttää kaksoiskappaleita ladattaessa. Reaaliaikaiset kuvakaappaukset vievät vähemmän muistia, ja tallennetut kuvat säilyvät.
<!-- /release-notes-lang:fi -->

</details>

<details>
<summary>Bahasa Indonesia (id)</summary>

<!-- release-notes-lang:id -->
- Grafik baru menampilkan hasil di statistik, layar pemilihan karakter, dan profil pemain.
- Grafik di Riwayat dan Pemain langsung mencakup semua hasil yang sesuai dengan filter tanpa perlu menggulir halaman.
- Jika Anda ikut dalam papan peringkat, pelacak memuat ketiga mode dan semua profil pemain terlebih dahulu di latar belakang.
- Koneksi Steam tetap aktif saat Anda membatalkan pemulihan instalasi.
- Tombol persetujuan untuk ikut peringkat, termasuk “Ya, izinkan”, tetap terlihat saat Anda menggulir teks atau saat pesan muncul. Di layar kecil, panel profil diciutkan tanpa mengubah preferensi Anda.
- Jika salinan lokal berkas simpanan karakter hilang atau sudah usang, pelacak mencoba membaca ulang berkas tersebut. Jika game menyimpan progres saat Anda mengonfirmasi, Anda perlu mengonfirmasi lagi.
- Saat izin tidak dapat diberikan, pelacak menjelaskan alasannya dan menawarkan opsi untuk mencoba lagi, memuat ulang daftar, atau memilih karakter. Jika beberapa karakter cocok, Anda yang memilih.
- Undangan papan peringkat memandu Anda memilih karakter. Lanjutkan melalui “Ketentuan papan peringkat” tanpa memberi izin lagi untuk karakter yang sama.
- Pelacakan tetap berjalan saat Anda membuka jendela atau menolak. Untuk memberi izin, tunggu hingga pertarungan berakhir lalu minta pelacakan dihentikan. Jika pertarungan dimulai sebelum itu, pelacakan berlanjut.
- Peserta dapat meninjau ketentuan dan menyetujui pengiriman hasil tanpa mengaktifkan kembali berbagi bahasa.
- Penolakan berlaku untuk karakter terpilih. Di “Semua karakter”, Anda dapat menghentikan seluruh partisipasi dan memilih untuk menyimpan atau menghapus data yang telah dipublikasikan.
- Laporan diagnostik lokal yang baru menampilkan persetujuan yang tercatat untuk karakter secara terpisah dari status berkas simpanan. Laporan juga menunjukkan kendala partisipasi dan status sinkronisasi terakhir yang diketahui. Salinan dari jendela persetujuan juga menunjukkan apakah karakter berubah, apakah Anda dapat mengonfirmasi, serta kode kesalahan terakhir jika ada.
- Di pengaturan peringkat atau jendela persetujuan, klik “Salin laporan diagnostik”, lalu tekan Ctrl+V di Steam. Jika penyalinan diblokir, teks sudah dipilih sehingga Anda cukup menekan Ctrl+C.
- Anda dapat meninjau laporan sebelum membagikannya. Laporan tidak memuat nama pemain, ID Steam, token, atau lokasi berkas. Tidak ada yang dikirim secara otomatis.
- FAQ menjelaskan urutan pemberian izin karakter, persetujuan ketentuan, dan proses masuk ke Steam, serta tempat menyalin laporan diagnostik.
- Pada versi pengembangan, jika migrasi dari instalasi lokal lama terhambat, peringatan kini tampil dengan benar dan diagnostik tetap dapat diakses.
- Panduan awal langsung membuka pilihan karakter, profil, dan pengaturan papan peringkat.
- Tekan Esc untuk menutup pilihan karakter saat berkas simpanan dibaca. Jendela tetap tertutup setelah pembacaan selesai.
- Gunakan Tab, Enter, dan Spasi di menu ringkas. Kategori pemain juga lebih mudah dipilih.
- Jika aplikasi gagal dimulai, Anda dapat mencoba lagi. Pratinjau notifikasi yang tidak lengkap tidak lagi menghambat pemuatan.
- Memuat ulang halaman tidak menghentikan pelacakan. Jika pengaturan mulai otomatis gagal disimpan, pilihan terakhir yang dikonfirmasi tetap terlihat bersama pesan kesalahan.
- Setelah gangguan lokal, log berlanjut dari peristiwa terakhir yang diterima. Respons terlambat dari sesi sebelumnya diabaikan.
- Peluncur Windows mencoba membaca kembali berkas status jika berkas tersebut tidak dapat diakses untuk sementara.
- Penangkapan gambar di Windows kini lebih andal dalam menangkap bingkai pertama jendela yang statis. Jika tampilan tidak berubah, pelacak dapat menunggu hingga 15 detik sebelum memulai ulang penangkapan gambar.
- Dalam mode otomatis, pelacak mengabaikan bingkai hitam dari metode cadangan sebelum mengenali teks. Transisi ke layar hitam tidak lagi memicu peringatan keliru bahwa game tersembunyi.
- Pelacak lebih cepat memulai ulang penangkapan gambar jika prosesnya tidak merespons saat game masih bergerak atau gambar tetap hitam selama satu detik saat game terlihat.
- Setelah kegagalan, pelacak memeriksa ulang jendela game dan overlay sebelum menggunakan metode tangkapan layar cadangan agar tidak menganalisis layar yang salah.
- Jika tangkapan layar hilang atau halaman berikutnya terlalu lama dimuat, Anda dapat mencoba lagi tanpa menutup antarmuka atau kehilangan gambar yang sudah tampil.
- Galeri mencegah duplikasi saat memuat gambar. Tangkapan layar langsung memakai lebih sedikit memori dan gambar yang disimpan tetap tersedia.
<!-- /release-notes-lang:id -->

</details>

<details>
<summary>Tiếng Việt (vi)</summary>

<!-- release-notes-lang:vi -->
- Các biểu đồ mới hiển thị kết quả trong phần thống kê, màn hình chọn nhân vật và hồ sơ người chơi.
- Biểu đồ ở trang Lịch sử và Người chơi bao gồm mọi kết quả khớp với bộ lọc ngay khi mở trang, không cần cuộn xuống.
- Nếu bạn tham gia bảng xếp hạng, ứng dụng sẽ tải trước dữ liệu của cả ba chế độ và hồ sơ của tất cả người chơi ở chế độ nền.
- Khi bạn hủy khôi phục bản cài đặt, kết nối với Steam vẫn được duy trì.
- Các nút đồng ý tham gia bảng xếp hạng, bao gồm “Có, cho phép”, vẫn hiển thị khi bạn cuộn hoặc khi có thông báo. Trên màn hình nhỏ, bảng hồ sơ tự thu gọn mà không thay đổi tùy chọn của bạn.
- Nếu bản sao cục bộ của tệp lưu nhân vật bị thiếu hoặc đã cũ, trình theo dõi sẽ thử đọc lại tệp. Nếu trò chơi lưu tiến trình trong lúc bạn xác nhận, bạn cần xác nhận lại.
- Nếu không thể cấp quyền, trình theo dõi sẽ giải thích lý do và đề xuất thử lại, làm mới danh sách hoặc chọn nhân vật. Nếu có nhiều nhân vật phù hợp, bạn tự chọn.
- Lời mời tham gia bảng xếp hạng hướng dẫn bạn chọn nhân vật. Nếu tạm dừng, hãy mở “Điều khoản bảng xếp hạng” để tiếp tục mà không cần cấp quyền lại cho cùng nhân vật.
- Việc mở cửa sổ hoặc từ chối không làm dừng theo dõi. Để cấp quyền, hãy đợi trận đấu kết thúc rồi yêu cầu dừng theo dõi. Nếu một trận đấu bắt đầu trong lúc đó, quá trình theo dõi vẫn tiếp tục.
- Người đang tham gia có thể xem lại điều khoản và xác nhận gửi kết quả mà không bật lại tính năng chia sẻ ngôn ngữ.
- Việc từ chối chỉ áp dụng cho nhân vật đã chọn. Trong “Tất cả nhân vật”, bạn có thể dừng tham gia cho mọi nhân vật và chọn giữ hoặc xóa dữ liệu đã công bố.
- Báo cáo chẩn đoán cục bộ mới hiển thị riêng sự đồng ý đã ghi nhận cho nhân vật và trạng thái tệp lưu. Báo cáo cũng nêu các trở ngại khi tham gia và trạng thái đồng bộ gần nhất đã biết. Bản sao từ hộp thoại cấp quyền còn cho biết nhân vật có thay đổi hay không, bạn có thể xác nhận hay không và mã lỗi gần nhất nếu có.
- Trong phần cài đặt bảng xếp hạng hoặc hộp thoại cấp quyền, nhấp vào “Sao chép báo cáo chẩn đoán”, rồi nhấn Ctrl+V trong Steam. Nếu thao tác sao chép bị chặn, văn bản đã được chọn sẵn để bạn nhấn Ctrl+C.
- Bạn có thể xem báo cáo trước khi chia sẻ. Báo cáo không chứa tên người chơi, ID Steam, mã thông báo hay đường dẫn tệp. Không có dữ liệu nào được gửi tự động.
- Mục câu hỏi thường gặp hướng dẫn lần lượt cách cấp quyền cho nhân vật, đồng ý với điều khoản và đăng nhập Steam, đồng thời chỉ nơi sao chép báo cáo chẩn đoán.
- Trong bản phát triển, nếu quá trình chuyển dữ liệu từ bản cài đặt cục bộ cũ bị chặn, cảnh báo sẽ hiển thị chính xác và bạn vẫn có thể mở phần chẩn đoán.
- Hướng dẫn bắt đầu mở trực tiếp phần chọn nhân vật, hồ sơ và cài đặt bảng xếp hạng.
- Nhấn Esc để đóng cửa sổ chọn nhân vật khi đang đọc tệp lưu. Cửa sổ vẫn đóng sau khi đọc xong.
- Dùng Tab, Enter và phím cách trong menu thu gọn. Việc chọn nhóm người chơi cũng dễ hơn.
- Nếu khởi động thất bại, bạn có thể thử lại. Bản xem trước thông báo chưa hoàn chỉnh không còn cản trở việc tải.
- Khi tải lại trang, quá trình theo dõi vẫn tiếp tục. Nếu không lưu được cài đặt tự động bắt đầu, lựa chọn đã xác nhận gần nhất vẫn hiển thị cùng thông báo lỗi.
- Sau khi kết nối cục bộ bị gián đoạn, nhật ký tiếp tục từ sự kiện nhận được gần nhất và bỏ qua phản hồi đến muộn từ phiên trước.
- Trình khởi chạy trên Windows sẽ thử đọc lại tệp trạng thái nếu tạm thời không truy cập được.
- Tính năng chụp hình trên Windows ít bỏ lỡ khung hình đầu tiên của cửa sổ tĩnh hơn. Nếu cảnh không thay đổi, trình theo dõi có thể chờ tối đa 15 giây trước khi khởi động lại quá trình chụp.
- Ở chế độ tự động, trình theo dõi bỏ qua các khung hình đen từ phương thức chụp dự phòng trước khi nhận dạng văn bản. Hiệu ứng mờ dần sang đen không còn gây cảnh báo nhầm rằng trò chơi bị che khuất.
- Trình theo dõi khởi động lại quá trình chụp nhanh hơn nếu quá trình này ngừng phản hồi khi trò chơi vẫn chuyển động hoặc hình chụp bị đen suốt một giây trong khi trò chơi vẫn hiển thị.
- Sau khi chụp thất bại, trình theo dõi kiểm tra lại cửa sổ trò chơi và lớp phủ trước khi dùng phương thức chụp màn hình dự phòng để tránh phân tích nhầm màn hình.
- Nếu thiếu ảnh chụp hoặc trang tiếp theo tải quá lâu, bạn có thể thử lại mà không cần đóng giao diện hoặc mất các ảnh đang hiển thị.
- Thư viện tránh hiển thị ảnh trùng khi tải. Tính năng chụp trực tiếp dùng ít bộ nhớ hơn và giữ nguyên ảnh đã lưu.
<!-- /release-notes-lang:vi -->

</details>

<details>
<summary>हिन्दी (hi)</summary>

<!-- release-notes-lang:hi -->
- आँकड़ों, पात्र चयन और खिलाड़ियों की प्रोफ़ाइल में अब नए ग्राफ़ नतीजे दिखाते हैं।
- इतिहास और खिलाड़ी पेज खोलते ही ग्राफ़ में फ़िल्टर से मेल खाने वाले सभी नतीजे दिखते हैं। स्क्रॉल करने की ज़रूरत नहीं है।
- अगर आप लीडरबोर्ड में भाग लेते हैं, तो ट्रैकर तीनों मोड और सभी खिलाड़ियों की प्रोफ़ाइल को बैकग्राउंड में पहले ही लोड कर लेता है।
- इंस्टॉलेशन की बहाली रद्द करने पर भी Steam से आपका कनेक्शन बना रहता है।
- रैंकिंग में शामिल होने की अनुमति देने वाले बटन, जिनमें “हाँ, अनुमति दें” भी शामिल है, स्क्रॉल करते समय या संदेश आने पर भी दिखाई देते हैं। छोटी स्क्रीन पर आपकी सेटिंग बदले बिना प्रोफ़ाइल पैनल सिमट जाता है।
- अगर पात्र की सेव फ़ाइल की स्थानीय कॉपी नहीं मिलती या पुरानी है, तो ट्रैकर फ़ाइल को फिर से पढ़ने की कोशिश करता है। अगर पुष्टि के दौरान गेम सेव होता है, तो आपको फिर से पुष्टि करनी होगी।
- अगर आप अनुमति नहीं दे पा रहे हैं, तो ट्रैकर इसका कारण बताता है और दोबारा कोशिश करने, सूची रीफ़्रेश करने या पात्र चुनने का विकल्प देता है। एक से अधिक पात्र मेल खाने पर आप खुद चुनते हैं।
- लीडरबोर्ड का निमंत्रण आपको पात्र चुनने में मदद करता है। बीच में रुकने पर “लीडरबोर्ड नियम” खोलकर आगे बढ़ें। उसी पात्र को फिर से अनुमति देने की ज़रूरत नहीं है।
- विंडो खोलने या भाग लेने से मना करने पर ट्रैकिंग जारी रहती है। अनुमति देने के लिए लड़ाई खत्म होने पर ट्रैकिंग रोकने का अनुरोध करें। इस बीच लड़ाई शुरू हो जाए तो ट्रैकिंग जारी रहेगी।
- मौजूदा प्रतिभागी भाषा साझा करना दोबारा चालू किए बिना शर्तें पढ़कर नतीजे भेजने की पुष्टि कर सकते हैं।
- मना करने का असर सिर्फ़ चुने हुए पात्र पर होता है। “सभी पात्र” में आप सबकी भागीदारी रोककर प्रकाशित डेटा रखने या हटाने का फ़ैसला कर सकते हैं।
- नई स्थानीय डायग्नोस्टिक रिपोर्ट में पात्र के लिए दर्ज सहमति और सेव फ़ाइल की स्थिति अलग-अलग दिखाई देती हैं। इसमें भागीदारी में आने वाली रुकावटें और सिंक की अंतिम ज्ञात स्थिति भी दिखती है। अनुमति विंडो से कॉपी करने पर रिपोर्ट में यह भी दिखता है कि पात्र बदला है या नहीं, पुष्टि की जा सकती है या नहीं और कोई त्रुटि हुई हो तो उसका आखिरी कोड क्या था।
- रैंकिंग सेटिंग या अनुमति विंडो में “डायग्नोस्टिक रिपोर्ट कॉपी करें” पर क्लिक करें, फिर Steam में Ctrl+V दबाएँ। अगर कॉपी करना ब्लॉक हो जाए, तो टेक्स्ट पहले से चुना होगा। बस Ctrl+C दबाएँ।
- शेयर करने से पहले आप रिपोर्ट देख सकते हैं। इसमें खिलाड़ियों के नाम, Steam आईडी, टोकन या फ़ाइल पाथ शामिल नहीं होते। कुछ भी अपने आप नहीं भेजा जाता।
- अक्सर पूछे जाने वाले सवालों में पात्र को अनुमति देने, शर्तें स्वीकार करने और Steam में साइन इन करने का क्रम और डायग्नोस्टिक रिपोर्ट कॉपी करने की जगह बताई गई है।
- डेवलपमेंट संस्करण में पुरानी स्थानीय इंस्टॉलेशन से डेटा स्थानांतरित करने में रुकावट आने पर अब चेतावनी सही ढंग से दिखती है और डायग्नोस्टिक रिपोर्ट उपलब्ध रहती है।
- शुरुआती गाइड से पात्र का चयन, प्रोफ़ाइल और लीडरबोर्ड सेटिंग्स सीधे खोल सकते हैं।
- सेव फ़ाइल पढ़ते समय Esc दबाकर पात्र चयन बंद करें। फ़ाइल पढ़ने के बाद विंडो बंद ही रहेगी।
- छोटे मेन्यू में Tab, Enter और स्पेसबार इस्तेमाल करें। खिलाड़ियों की श्रेणियाँ चुनना भी आसान हो गया है।
- ऐप शुरू न हो तो फिर से कोशिश करें। अधूरा सूचना पूर्वावलोकन अब लोड होने में बाधा नहीं बनता।
- पेज रीफ़्रेश करने पर ट्रैकिंग जारी रहती है। अपने आप शुरू होने की सेटिंग सेव न हो तो पिछला पुष्ट विकल्प और त्रुटि संदेश दिखाई देते हैं।
- स्थानीय कनेक्शन लौटने पर लॉग आखिरी मिली घटना से आगे बढ़ता है। पिछले सत्र के देरी से आए जवाब अनदेखे किए जाते हैं।
- स्थिति फ़ाइल कुछ समय के लिए उपलब्ध न हो तो Windows लॉन्चर उसे फिर से पढ़ने की कोशिश करता है।
- Windows में स्थिर विंडो का पहला फ़्रेम अब ज़्यादा भरोसेमंद तरीके से कैप्चर होता है। दृश्य न बदलने पर ट्रैकर कैप्चर दोबारा शुरू करने से पहले 15 सेकंड तक इंतज़ार कर सकता है।
- ऑटोमैटिक मोड में ट्रैकर टेक्स्ट पहचानने से पहले वैकल्पिक कैप्चर के काले फ़्रेम हटा देता है। दृश्य धीरे-धीरे काला होने पर अब गेम छिपने की गलत चेतावनी नहीं आती।
- अगर गेम में हलचल के बावजूद कैप्चर जवाब देना बंद कर दे या गेम दिखाई देने पर भी कैप्चर एक सेकंड तक काला रहे, तो ट्रैकर कैप्चर जल्दी दोबारा शुरू करता है।
- कैप्चर विफल होने पर ट्रैकर वैकल्पिक स्क्रीन कैप्चर का उपयोग करने से पहले गेम विंडो और ओवरले की फिर से जाँच करता है, ताकि गलत स्क्रीन का विश्लेषण न हो।
- स्क्रीनशॉट न मिले या अगला पेज लोड होने में बहुत देर लगे तो इंटरफ़ेस बंद किए या दिख रहे स्क्रीनशॉट खोए बिना फिर से कोशिश करें।
- गैलरी लोड करते समय एक ही तस्वीर दो बार नहीं दिखती। लाइव स्क्रीनशॉट कम मेमोरी लेते हैं और सेव की गई तस्वीरें बनी रहती हैं।
<!-- /release-notes-lang:hi -->

</details>

<details>
<summary>Português (Portugal) (pt-pt)</summary>

<!-- release-notes-lang:pt-pt -->
- Novos gráficos mostram os seus resultados nas estatísticas, na seleção de personagem e nos perfis dos jogadores.
- Os gráficos do Histórico e de Jogadores incluem todos os resultados filtrados assim que abre a página, sem ter de a percorrer.
- Se participar na classificação, o tracker pré-carrega os três modos e todos os perfis de jogadores em segundo plano.
- Se cancelar a recuperação de uma instalação, a ligação ao Steam mantém-se ativa.
- Os botões de autorização da classificação, incluindo «Sim, autorizar», continuam visíveis ao percorrer o texto ou quando surge uma mensagem. Em ecrãs pequenos, o painel do perfil recolhe-se sem alterar a sua preferência.
- Se a cópia local do jogo guardado da personagem faltar ou estiver desatualizada, o tracker tenta voltar a ler o ficheiro. Se o jogo guardar o progresso durante a confirmação, terá de confirmar novamente.
- Se a autorização estiver bloqueada, o tracker explica o motivo e permite tentar novamente, atualizar a lista ou escolher uma personagem. Se houver várias correspondências, a escolha é sua.
- O convite para a classificação orienta a escolha da personagem. Em «Termos do quadro de líderes» pode retomar a inscrição sem voltar a autorizar a mesma personagem.
- Abrir a janela ou recusar mantém a monitorização ativa. Para autorizar, aguarde pelo fim do combate e peça para parar a monitorização. Se entretanto começar outro combate, a monitorização continua.
- Quem já participa pode rever os termos e confirmar o envio dos resultados sem reativar a partilha do idioma.
- A recusa aplica-se à personagem selecionada. Em «Todas as personagens» pode terminar a participação de todas e optar por manter ou retirar os dados publicados.
- O novo diagnóstico local distingue a autorização registada para a personagem do estado do jogo guardado. Indica também o que impede a participação e o último estado de sincronização conhecido. Se copiar a partir da janela de autorização, o relatório indica ainda se a personagem mudou, se pode confirmar e o último código de erro, caso exista.
- Nas definições da classificação ou na janela de autorização, clique em «Copiar diagnóstico» e prima Ctrl+V no Steam. Se a cópia estiver bloqueada, o texto já está selecionado para usar Ctrl+C.
- Pode consultar o relatório antes de o partilhar. Não contém nomes de jogadores, identificadores do Steam, tokens ou caminhos de ficheiros. Nada é enviado automaticamente.
- As perguntas frequentes indicam a ordem para autorizar a personagem, aceitar os termos e iniciar sessão no Steam, bem como onde copiar o diagnóstico.
- Na versão de desenvolvimento, se a migração de uma instalação local anterior ficar bloqueada, o aviso é apresentado corretamente e o diagnóstico continua disponível.
- O guia inicial abre diretamente a seleção de personagem, o perfil e as definições da classificação.
- Prima Esc para fechar a seleção durante a leitura do jogo guardado. A janela mantém-se fechada no fim da leitura.
- Navegue no menu compacto com Tab, Enter e Espaço. É mais fácil selecionar as categorias de jogadores.
- Se o arranque falhar, pode tentar novamente. Uma pré-visualização incompleta da notificação já não impede o carregamento.
- Atualizar a página mantém a monitorização ativa. Se a opção de arranque automático não for guardada, a última escolha confirmada continua visível com um aviso de erro.
- Após uma interrupção local, o registo retoma a partir do último evento recebido e ignora respostas tardias da sessão anterior.
- O lançador do Windows volta a ler o ficheiro de estado se este ficar temporariamente indisponível.
- A captura do Windows regista com maior fiabilidade a primeira imagem de uma janela estática. Se a cena não mudar, o tracker pode aguardar até 15 segundos antes de reiniciar a captura.
- No modo automático, o tracker exclui imagens pretas da captura alternativa antes de ler o texto. As transições para um ecrã preto já não geram falsos avisos de que o jogo está oculto.
- O tracker reinicia a captura mais depressa se esta deixar de responder enquanto há movimento no jogo ou se ficar preta durante um segundo com o jogo visível.
- Após uma falha, o tracker volta a verificar a janela do jogo e eventuais sobreposições antes de recorrer à captura de ecrã para evitar analisar o ecrã errado.
- Se faltar uma captura ou a página seguinte demorar demasiado, pode tentar novamente sem fechar a interface nem perder as capturas visíveis.
- A galeria evita duplicados ao carregar. As capturas em direto ocupam menos memória e as imagens guardadas são preservadas.
<!-- /release-notes-lang:pt-pt -->

</details>

<!-- release-notes-i18n:end -->
