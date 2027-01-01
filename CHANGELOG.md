# Changelog - homeassistant-finder-you

Tutte le modifiche degne di nota a questa integrazione personalizzata per Home Assistant sono documentate in questo file.

## [0.3.7] - 2027-01-01

### Corretto
- **Un pulsante poteva muovere le tapparelle di un altro**: i gruppi erano riconosciuti da un pezzo del contatore di pressioni del pulsante, che cambia ogni 256 messaggi e può diventare uguale a quello di un altro pulsante. Il 30/12/2026 il pulsante della cucina ha preso così il vecchio codice del piano terra, e la correzione automatica chiudeva anche la porta finestra. Ora ogni pulsante è riconosciuto dal suo **indirizzo**, unico e fisso, più la coppia di tasti premuta (i pulsanti a 4 tasti sono due gruppi).
- **Una pressione conta una volta sola**: i 4 messaggi dei moduli a muro, il messaggio di rilascio dei pulsanti senza batterie e le copie rilanciate dalla mesh anche dopo decine di secondi non sono più contati come pressioni diverse.

### Modificato
- I gruppi già appresi vengono collegati al loro pulsante mantenendo nome, impostazioni, tapparelle aggiunte a mano e contatori. I gruppi con un vecchio codice di cui non si conosce il pulsante vengono eliminati e riappresi alle prime pressioni.
- Sensore *Osservazioni*: l'attributo `codice_gruppo` diventa `pulsante` (indirizzo + coppia di tasti).
- **ESP32 (`esphome/finder-ble-1.yaml`)**: finestra di scansione BLE portata da 320 ms a 240 ms (intervallo invariato a 320 ms). Con l'ascolto BLE al 100% il WiFi a 2,4 GHz degli ESP32 restava senza tempo radio e l'access point registrava moltissime ritrasmissioni; con l'ascolto al 75% le ritrasmissioni sono calate subito. Va riflashato ogni nodo ESP32; l'integrazione in HA non cambia.

## [0.3.6] - 2026-11-24

### Corretto
- **L'integrazione non si avviava con la 0.3.5** (`CheckUser: HTTP 401`, setup in retry): il server Finder risponde alla chiamata iniziale `CheckUser`, inviata senza credenziali come fa l'app Android, con HTTP 401 ma con una risposta gRPC valida. La 0.3.5 trattava ogni codice HTTP diverso da 200 come errore. Ora il codice HTTP conta solo se la risposta non è gRPC (pagina di errore in testo, es. "no healthy upstream"); altrimenti si procede come nella 0.3.4.

## [0.3.5] - 2026-11-22

### Corretto
- **Risposte anomale del cloud gestite come guasto del cloud**: quando il server Finder rispondeva con una pagina di errore HTTP (es. 503) o con dati illeggibili, l'integrazione provava a decodificarli come protobuf e falliva con `ValueError: unsupported wire type`, mostrato come "Unexpected error" con traceback. Ora l'errore diventa `FinderCloudError` (es. `GetPlant: HTTP 503: no healthy upstream`), il coordinator usa i dati in cache come per gli altri guasti del cloud e nel log resta una sola riga "Cloud poll failed".
- Risposte gRPC compresse (gzip/deflate): ora vengono decompresse. L'integrazione dichiarava di accettarle ma non le decomprimeva.

## [0.3.4] - 2026-11-13

### Corretto
- Nomi degli ESP32 nel menu *ESP32 preferito*: rimossi gli ultimi usi di API deprecate (`device_registry.devices` come mappa, non più valido da HA 2027.9, e `DeviceEntry.config_entries`, da HA 2027.10). Ora si leggono solo i dispositivi delle integrazioni ESPHome con `async_entries_for_config_entry`.

## [0.3.3] - 2026-11-13

### Corretto
- **Thread-safety**: `_handle_ble_adv_event` (eventi `esphome.finder_ble_adv`) non era marcato `@callback`, quindi Home Assistant lo eseguiva in un thread dell'executor invece che nell'event loop. Da lì partivano `async_update_listeners()`, `async_set_updated_data()` e `async_write_ha_state()` fuori dal loop: con le versioni recenti di HA ogni aggiornamento generava un `RuntimeError` ("calls async_write_ha_state from a thread other than the event loop", migliaia di occorrenze) e lo stato delle entità (posizione, in apertura/chiusura, segnale, ricezione) si aggiornava a intermittenza.
- Rimosso l'uso di `DeviceEntry.config_entries` (deprecato, non funzionerà più da HA 2027.10): si usa `config_entry_id`, con ripiego per i core più vecchi.

### Modificato
- Il messaggio "Cloud poll failed" riporta ora anche il tipo di eccezione (es. `TimeoutError`) e non più solo il testo, spesso vuoto.

## [0.3.2] - 2026-11-09

### Aggiunto
- Menu **ESP32 preferito** su ogni tapparella (*auto* o l'ESP32, con il nome che ha in HA, da provare per primo). Un ESP32 spento compare come "(non disponibile)": la scelta resta salvata e la tapparella si comporta come *auto*. Scelte salvate in `.storage/finder_you_preferred_nodes`.

### Modificato
- **Sessione cloud stabile attiva di default** (il fork è pensato per il gateway 1Y.GU.005); si può disattivare da *Configura*. Chi l'aveva già impostata da *Configura* mantiene la propria scelta.
- Il file `/config/finder_you_mappa_personalizzata.yaml` non viene più creato: al primo avvio i suoi valori vengono importati nei menu *ESP32 preferito* e il file rinominato `.importato`.
- **Segnale BLE**: media calcolata separatamente per ogni ESP32; il sensore mostra l'ESP32 migliore, gli attributi la media di ciascuno.

### Corretto
- Con più ESP32 i frame ricevuti da `finder-ble-2` venivano attribuiti a `finder_ble_1` (bastava la parola "finder" in comune): ora il nodo si riconosce dal nome ESPHome esatto. Di conseguenza la scelta dell'ESP32 per i comandi non teneva conto del secondo nodo.
- Quando due ESP32 ricevevano lo stesso frame, il segnale del secondo veniva scartato insieme al doppione.

## [0.3.1] - 2026-11-08

### Aggiunto
- **Membri manuali nei gruppi**: menu *Aggiungi tapparella* e *Rimuovi tapparella aggiunta a mano* (nuova piattaforma `select`) su ogni dispositivo gruppo, per le tapparelle che l'apprendimento non vede (es. segnale troppo debole perché l'ESP32 ne senta l'avvio). I membri manuali sono sempre inclusi e indicati come "(manuale)"; come prova che il comando di gruppo è stato eseguito contano solo i membri appresi.
- Stato **Debole** nel sensore *Ricezione*: ricevuta direttamente ma con segnale medio sotto −90 dBm.

### Corretto
- Le entità di un membro rimosso vengono eliminate e ricreate correttamente se il membro viene riaggiunto.

## [0.3.0] - 2026-11-08

### Aggiunto
- **Gruppi in Home Assistant**: ogni gruppo di pulsante/scenario appreso è un dispositivo "Gruppo Finder `<codice>`" con interruttore *Correzione automatica*, un interruttore *Includi `<tapparella>`* per ogni membro, sensori *Correzioni* e *Osservazioni*, pulsante *Dimentica gruppo* (nuova piattaforma `button`). Le entità compaiono da sole quando un gruppo viene appreso; il nome si dà rinominando il dispositivo.
- **Segnale BLE** (dBm, media al minuto, con storico) e **Ricezione** (diretta / solo via mesh) su ogni dispositivo tapparella (`signal_tracker.py`).
- Configurazione del nodo ESP32 nel repository: `esphome/finder-ble-1.yaml` e `esphome/finder_relay.h` (inoltro senza limite per MAC, contatore comandi, ottimizzazioni per ESP32 rev 3.1).

### Modificato
- Tutti gli scenari raggruppati nel dispositivo **"Scenari Finder YOU"** (prima un dispositivo per scenario); `entity_id` invariati, i vecchi dispositivi vuoti vengono rimossi all'avvio.
- Impostazioni dei gruppi salvate in HA (`.storage/finder_you_groups`) invece che nel file YAML; la sezione `gruppi:` di `finder_you_mappa_personalizzata.yaml` viene rimossa automaticamente.
- README e ROUTING.md aggiornati.

## [0.2.0] - 2026-11-08

### Aggiunto
- **Recupero dei comandi di gruppo** (`group_supervisor.py`): i frame comando da 15 byte di pulsanti e scenari vengono riconosciuti (gruppo = byte 1-3, codice = byte 4). L'integrazione impara da sola quali tapparelle avviano il motore dopo ogni comando di gruppo e in che direzione; ai comandi successivi, le tapparelle del gruppo che dopo 2,5 s non si sono mosse nella direzione attesa (e non sono già al bersaglio) ricevono il comando singolo via BLE/cloud. Regole di sicurezza: niente per codici sconosciuti, niente se nessun membro si è mosso, una correzione per comando, annullata da un comando più recente.
- Sezione `gruppi:` nella mappa personalizzata: `nome`, `correzione: si/no`, `esclusi`, più membri/codici/osservazioni appresi.
- Sensore diagnostico **Group corrections** (dispositivo Gateway Finder YOU), con i gruppi appresi negli attributi.

## [0.1.5] - 2026-11-08

### Aggiunto
- Icona dell'integrazione (`brand/icon.png`, `brand/icon@2x.png`), mostrata da Home Assistant 2026.3+.

### Modificato
- README riscritto: differenze rispetto al progetto originale (gateway 1Y.GU.005, ESP32 e mesh), installazione dal fork, limiti noti, crediti.

## [0.1.4] - 2026-11-08

### Aggiunto
- **Mappa personalizzata** `/config/finder_you_mappa_personalizzata.yaml` (modulo `routing_map.py`): generata automaticamente con tutte le tapparelle a `auto` e con istruzioni in testa; scrivendo il nome di un ESP32 al posto di `auto` quell'ESP32 viene provato per primo. Nuove tapparelle ed elenco ESP32 aggiornati da soli, valori utente conservati, modifiche rilette senza riavviare HA, file con errori mai sovrascritto.
- Nel log, per ogni conferma BLE: tempo impiegato, ESP32 usato e se la conferma è arrivata diretta o rilanciata dalla mesh.
- `ROUTING.md`: come funziona la scelta dell'ESP32 e come estenderla.

### Modificato
- Attesa della conferma BLE ridotta da 3,5 s a **2,0 s** prima di ritentare / passare al cloud.
- Scelta dell'ESP32 solo in base al segnale (più la mappa personalizzata).

### Rimosso
- Regole specifiche della casa dell'autore originale: `NODE_ADJACENCY_MAP`, `SOURCE_MAC_TO_NODE_MAP`, mappe parole chiave stanza → ESP32 (`_get_affinity_node`, alias map). Restano nella cronologia git al commit `bb921a6`.

## [0.1.3] - 2026-11-08

### Aggiunto
- **Stato dalle tapparelle fuori portata tramite la mesh**: i frame di stato rilanciati dalla mesh YESLY (primo byte con bit `0x40`) non sono cifrati e contengono nei byte 0-3 le ultime 4 cifre del MAC del dispositivo di origine. Ora vengono associati alla tapparella d'origine (solo se il MAC risulta nell'inventario dell'impianto) invece di essere scartati: un solo ESP32 riceve lo stato anche delle tapparelle che non sente direttamente. Esempio reale:
  - diretto `05:61:06:00:F3:EB` → `06 00 F3 EB B1 3D 00 00 42 01 13`
  - rilancio `05:61:03:20:F2:3E` → `46 00 F3 EB B1 3D 00 00 42 01 13`
- Deduplicazione tra copia diretta e copia rilanciata dello stesso frame.
- **Stato "in apertura"/"in chiusura"** delle tapparelle dal byte 6 del frame di stato (`0x01` in salita, `0x10` in discesa, `0x00` ferma), con scadenza automatica dopo il tempo di corsa + 10 s.

## [0.1.2] - 2026-11-07

### Modificato
- I sensori diagnostici (Telemetry age, Last command age, Handshake age, Cloud reconnections) sono ora raggruppati nel dispositivo **"Gateway Finder YOU"** e compaiono nella pagina dell'integrazione. `unique_id` ed `entity_id` invariati; rimosso il prefisso "Gateway" dai nomi delle entità perché ora è nel nome del dispositivo.

## [0.1.1] - 2026-11-07

### Aggiunto
- **Sessione cloud stabile** (opzione in *Finder YOU → Configura*), per impianti il cui cloud non invia telemetria delle tapparelle (es. gateway 1Y.GU.005: `subscribe-plant` risponde `10 01 40 03`, nessun campo posizione #12/#13 in `GetPlant`). Su questi impianti il gateway resta legato alla prima sessione cloud: ogni ri-handshake lasciava i comandi accettati dal cloud ma mai eseguiti fino al riavvio del gateway. Con l'opzione attiva:
  - nessun rehandshake preventivo e nessun reclaim in-line dopo comandi non verificati;
  - i timeout occasionali di `GetPlant` non chiudono la sessione (drop solo dopo 3 fallimenti consecutivi o su errore di connessione reale);
  - polling ogni 120 s invece di 30 s.
- **Stop via cloud**: senza nodo BLE disponibile, lo stop invia `SetOpenPercent` alla posizione stimata dai tempi di corsa (Ch1T1/Ch1T2); con posizione di partenza ignota durante un'apertura/chiusura completa si assume l'estremo opposto.
- Sensore diagnostico **Gateway cloud reconnections** (contatore delle ricostruzioni della sessione cloud).
- Traduzione italiana (`translations/it.json`) e test `tests/test_stable_session.py`.

## [Unreleased]

### Aggiunto
- **Meccanismo di Auto-Reconnect & Self-Healing Sessione Cloud (Anti-Stall)**:
  - In `coordinator.py`, introdotto il conteggio dei fallimenti consecutivi di polling (`_consecutive_update_failures`).
  - Se il polling fallisce ripetutamente (2-3 volte consecutive per drop HTTP/2 o GOAWAY silenzioso), l'OAuth token cached viene invalidato forzando un ri-login completo e ripristino istantaneo dello stream gRPC.
  - Implementato fallback su cache locale per i primi 5 cicli (~75s) in caso di micro-disconnessioni transitorie per prevenire eccezioni `UpdateFailed`.
- **Resilienza Disponibilità Entità (Zero Punti Esclamativi su Cloud Drop)**:
  - In `cover.py`, `light.py` e `switch.py`, implementato l'override esplicito del metodo `@property def available(self) -> bool`.
  - Le entità rimangono marcate come disponibili (`available=True`) se il routing mesh BLE locale o lo stato ripristinato/memorizzato in cache sono validi, impedendo che i dispositivi diventino `unavailable` con punto esclamativo in Home Assistant / HomeKit durante brevi fluttuazioni del cloud Finder.
- **Fallback Cloud Deterministico a 3.0s con Conferma Telemetrica Reale**:
  - In `coordinator.py`, implementato `_state_change_events` con `BLE_STATE_CONFIRMATION_TIMEOUT = 3.0s`: `async_switch_on` e `async_switch_off` inviano il comando BLE locale (max 2 nodi esphome con gap 300ms) e attendono fino a 3.0s per l'arrivo della telemetria fisica reale dalla rete mesh.
  - Se entro 3.0s il relè fisico non conferma la commutazione, l'integrazione attiva il comando discreto su Finder Cloud (`c.switch_on` / `c.switch_off`), evitando doppi toggle ravvicinati o spegnimenti accidentali.
- **Protezione Anti-Rimbalzo Stato (Lock Temporale Canale & Guardia BLE)**:
  - In `coordinator.py`, introdotto `CHANNEL_STATE_LOCK_WINDOW` (15s) e il tracciamento `_channel_lock_until` su ogni operazione di spegnimento/accensione/dimmerazione.
  - In `_async_update_data`, il polling periodico cloud Finder non sovrascrive più lo stato locale se il canale si trova nella finestra di lock, eliminando il rimbalzo su `ON` causato dalla latenza del gateway cloud.
  - In `topology.py`, estesa la finestra di guardia `_tx_guard_until` (`BLE_TX_GUARD_DURATION` = 6.0s) per ignorare telemetrie mesh BLE ritardate post-comando.
- **Risoluzione Automatica Nodi ESPHome via Registry (`device_id`) & Affinità Stanza**:
  - In `topology.py`, aggiunto resolver intelligente `_resolve_esphome_node` che mappa i `device_id` degli eventi `esphome.finder_ble_adv` direttamente al nome del nodo ESPHome e all'area/stanza (sfruttando `dr.async_get(hass)` e keyword alias).
  - Implementata affinità per stanza/nome in `select_best_node` (es. priorità automatica a `bluetooth_proxy_sara` per dispositivi in Camera di Sara / Cameretta).
- **Supporto Telemetria Live per Dimmer Finder YESLY 15.21**:
  - In `coordinator.py` (`handle_ble_device_state_update`), aggiunto supporto dedicato per i dimmer YESLY 15.21: l'aggiornamento della percentuale non viene più confuso con le tapparelle (`Shutter`), ma aggiorna lo stato relè (`is_on`) e il livello `brightness` nel canale luce.

### Modificato
- **Serializzazione Radio RF su Gruppi Luce (`_ble_switch_lock`) & Verifica Preventiva Stato Cloud pre-Comando (`coordinator.py`)**:
  - **Serializzazione BLE Anti-Collisione (`_ble_switch_lock`, `BLE_GROUP_STAGGER_TIMEOUT = 1.2s`, `BLE_POST_ACK_QUIET_GAP = 0.20s`, `BLE_MIN_INTER_TX_GAP = 0.35s`)**: quando un aiutante gruppo (`light.luci_esterne`) o un'automazione (`Tramonto`/`Alba`) comanda più luci contemporaneamente, i dispatch `finder_mesh_click` vengono serializzati evitando che più proxy ESP32 trasmettano nello stesso millisecondo accecandosi a vicenda in RX. Il timer di conferma (`BLE_STATE_CONFIRMATION_TIMEOUT = 4.5s`) parte dall'effettivo istante di trasmissione radio di ciascuna luce.
  - **Ri-lettura Stato Corrente dal Cloud prima di ogni Comando Cloud (`_fetch_cloud_channel_state`, `_execute_cloud_switch_with_state_check`)**: prima di inviare qualsiasi comando `switch_on`, `switch_off` o `set_brightness` al Cloud Finder (sia in fallback sia per riallineamento), viene riletto lo stato aggiornato dell'impianto tramite `GetPlant`. Se il Cloud riporta il canale già nello stato desiderato (es. commutazione BLE già propagata dal Gateway YESLY in ~4.25s), lo stato locale viene allineato e l'invio del comando Cloud viene soppresso, prevenendo doppi toggle che spegnerebbero la luce. Se invece lo stato Cloud rivela un disallineamento rispetto allo stato locale HA (es. locale `ON` ma Cloud `OFF`), lo stato viene riallineato ed eseguito correttamente.
- **Fix Blocco Tapparelle su Inversione/Riapertura, Protezione Slot GATT `05:61:*` e Telemetria Passiva Multi-Proxy (`topology.py`, `coordinator.py`)**:
  - **Guardia Anti-Connessione GATT (`05:61:*`)**: installato intercettore selettivo in `topology.py` (`_install_bleak_finder_guard`) su `HaBleakClientWrapper.connect` per bloccare tentativi di connessione GATT parassita verso i dispositivi Finder YESLY (`05:61:*`, che comunicano esclusivamente in modalità connectionless advertisement), prevenendo il blocco del firmware degli attuatori 13.S2 durante la corsa e la saturazione dei 3 slot GATT dei proxy ESP32 (`slots=0/3 free`), lasciando inalterati i dispositivi GATT legittimi (es. serratura Tedee `EF:61:*`, LED `BE:28:*`).
  - **Listener Passivo Nativo Home Assistant Bluetooth (`rc-switch` / tutti i proxy)**: registrato callback passivo (`bluetooth.async_register_callback`) sul bus Bluetooth nativo di Home Assistant per ricevere i manufacturer data Finder (`0x0DF2`) da tutti gli scanner/proxy ESPHome (incluso `rc-switch` in camera media a `-84 dBm`, 10 dB più forte di `esphome-web-cef3a0`), con deduplicazione di 200ms rispetto agli eventi `esphome.finder_ble_adv`.
  - **Cancellazione Immediata Fallback Cloud in Volo e Stima Posizione Intermedia (`coordinator.py`)**: introdotto tracciamento e cancellazione immediata del task attivo (`_shutter_active_tasks` / `_cancel_shutter_active_task`) quando l'utente invia un nuovo comando o `STOP` sulla stessa tapparella, evitando che un fallback Cloud precedente resti appeso nel `_send_lock` (fino a 3x180s) e sovrascriva il nuovo comando. Aggiunto `_estimate_shutter_position_now` per calcolare la posizione raggiunta in base al tempo di corsa trascorso in caso di inversione di marcia o stop a metà corsa.
  - **Prevenzione Inversione Stato Relè su Comandi Ripetuti (`coordinator.py`)**: esteso il controllo `has_direct_telemetry(ble_dev, max_age=60.0)` in `async_switch_on` e `async_switch_off` a tutti i dispositivi BLE (inclusi i relè 13.72/13.22 oltre ai dimmer 15.71), evitando che comandi `turn_on`/`turn_off` ripetuti da automazioni (es. `Tramonto`) su un relè già nello stato desiderato vengano inoltrati al Cloud Finder provocando un impulso passo-passo di inversione da parte del Gateway.
  - **Selezione Intelligente Proxy Alternativo e Doppio Invio su RSSI Marginale (`topology.py`, `coordinator.py`)**: rimosso il fallback cieco su `esp32_bluetooth_proxy_18264c` (Sala) quando la telemetria RSSI ha più di 5 minuti; ora `select_alternate_node` utilizza lo storico RSSI più recente e la mappa di adiacenza fisica dei nodi (`NODE_ADJACENCY_MAP`), inviando proattivamente il comando su primario + secondario (distanziati di `0.55s`) per le tapparelle con segnale marginale (`< -85 dBm`).
- **Fix Rimbalzo Slider UI Tapparelle durante la Corsa (`cover.py`, `coordinator.py`)**:
  - Risolto bug in `cover.py` (`FinderYouCover._send`) che sovrascriveva `self.coordinator.data[shutter_uuid] = target_position` *prima* di invocare `coordinator.async_set_position`: ciò faceva leggere a `async_set_position` una posizione di partenza già uguale al target (`from=71% -> to=71%`), azzerando il calcolo della durata di corsa (`travel=0.0s`) e corrompendo `_shutter_start_pos`. Di conseguenza, i pacchetti BLE di avvio emessi dall'attuatore 13.S2 con la reale posizione di partenza (es. `28%` a `t=2.56s`) venivano scambiati per arresti intermedi (`abs(28 - 71) >= 1`), causando il rimbalzo dello slider UI sul valore iniziale fino al termine della corsa.
  - In `coordinator.py` (`handle_ble_device_state_update`), blindata la gestione dei frame BLE durante la finestra di guardia (`_shutter_guard_until`): i beacon che riportano la posizione di partenza (`abs(percent - start_pos) <= 1`) vengono sempre riconosciuti come telemetria di avvio/movimento (confermando l'ACK ma mantenendo fermo lo slider UI sul `target_pct`), rimuovendo lo sblocco prematuro a `1.5s`.
- **Fix Fallback Cloud Tapparelle su Mancato ACK BLE & Risoluzione Zone Morte Micro-Regolazioni (`coordinator.py`)**:
  - In `coordinator.py` (`async_set_position`), rimosso il falso successo `if ble_dispatched: return` in caso di timeout ACK su tutti i nodi BLE: se il pacchetto radio non viene confermato dal movimento fisico della tapparella, il flusso ora scala tempestivamente sul fallback deterministico Finder Cloud (`c.set_open_percent`), impedendo che i comandi successivi cadano nel vuoto a motore fermo.
  - In `coordinator.py` (`handle_ble_device_state_update`), introdotta tolleranza dinamica di arrivo `arrival_tolerance = 1 if target_delta <= 5 else 3` e soglia di movimento `abs(percent - start_pos) >= 1` (invece del rigido `> 2`), eliminando la zona morta sulle micro-regolazioni (es. 52% -> 48%) che causava il rifiuto del feedback e il rimbalzo continuo sul vecchio valore. Aggiunto inoltre lo sblocco immediato della guardia se l'attuatore conferma di non essersi mosso (`percent == start_pos` dopo 1.5s).
- **Guardia Corsa Dinamica Tapparelle su Parametri Relè (`Ch1T1`/`Ch1T2` + 5s), Priorità Affinità Stanza e Verifica BLE (`api/plant.py`, `cover.py`, `coordinator.py`, `topology.py`)**:
  - In `api/plant.py`, aggiunto `extract_shutter_durations` per leggere direttamente dal blob JSON di configurazione hardware del relè (campo protobuf `12` -> `6.#1`) i tempi massimi di apertura (`Ch1T1`) e chiusura (`Ch1T2`) impostati su ciascun attuatore Finder `13.S2` / `13.72` (es. `16s` su Finestra Sx Soggiorno, `35s` su Portafinestra Dx Soggiorno, `30s` su Cucina/Camera Media, `26s`/`25s`/`13s`).
  - In `coordinator.py` (`_compute_shutter_travel_guard`, `_schedule_shutter_guard_check`, `_on_shutter_guard_expired`), sostituita la guardia a tempo fisso con una guardia dinamica calibrata sulla singola manovra: `guard_s = (T_max * |target - current| / 100.0) + 5.0s`. Se la tapparella viene fermata in una posizione intermedia (pacchetto BLE post-avvio con `abs(percent - start_pos) > 2`) o allo scadere esatto di `guard_s`, lo stato viene sbloccato e aggiornato tempestivamente.
  - In `topology.py` (`select_best_node`), data priorità al proxy con affinità di stanza (`_get_affinity_node`, es. `esp32_bluetooth_proxy_18264c` per `sala`/`soggiorno`/`pranzo`) rispetto a ricezioni RSSI deboli da altre stanze (`< -68 dBm`, es. `-77 dBm` da `bluetooth_proxy_sara`), evitando l'invio di comandi tapparella da proxy distanti. Aggiunto inoltre `select_alternate_node` deterministico.
  - In `coordinator.py` (`async_set_position`), aggiunta verifica dell'ack BLE entro `3.5s` con retry automatico sul proxy alternativo in caso di pacchetto radio perso; unificati `async_open` (`100%`) e `async_close_shutter` (`0%`) su `async_set_position` idempotente e abilitato `CoverEntityFeature.STOP` in `cover.py`.
- **Fix Auto-Spegnimento Dimmer 15.21 (`Luce tavolo da pranzo`) & Isolamento Payload BLE per Famiglia**:
  - Risolto bug critico in `topology.py` che decodificava `byte_list[6]` (bit relè `0x01`/`0x10`) anche per i dimmer (`1521`/`1571`) e le tapparelle (`13S2`), generando 6–10 oscillazioni `OFF -> ON -> OFF` al secondo quando il dimmer era acceso (`byte_list[4] > 0` ma `byte_list[6] & 0x01 == 0`). Ora `byte_list[6]` viene decodificato esclusivamente per i relè `1322`/`1372`, `byte_list[4]` per i dimmer `1521`/`1571` e `byte_list[5]` per le tapparelle `13S2`.
  - Risolto bug critico in `coordinator.py` (`handle_ble_device_state_update`) dove la ricezione del pacchetto BLE del dimmer (`if is_dimmer_light:`) non verificava `_pending_ble_target` e non invocava `change_evt.set()`. All'accensione del dimmer via BLE locale, il wait andava sempre in timeout dopo 3.0s attivando il Cloud Fallback (`c.switch_on`), il quale inviava un secondo impulso di toggle via Gateway spegnendo fisicamente la luce dopo 3–4 secondi.
  - Introdotto `BLE_DIMMER_CONFIRMATION_TIMEOUT = 4.5s`, `_pending_ble_dimmer_target` e finestra di guardia durante la rampa di fade del dimmer in `handle_ble_device_state_update` e `async_set_brightness`, eliminando il rimbalzo dello slider in UI durante la transizione di luminosità e preservando l'ultimo valore `brightness > 0` in `light.py`.
- **Protezione Anti-Inversione Toggle (`finder_mesh_click`) & Coalescing per Canale (`Luce Corridoio` / `Luce Ingresso`)**:
  - In `coordinator.py` (`async_switch_on`, `async_switch_off`), introdotti deduplicazione dei comandi identici già in volo (`_pending_ble_target`), deduplicazione post-conferma entro la finestra di guardia (`_ble_confirm_guard_until`), sequence counter per canale (`_channel_cmd_seq`) e guardia anti-inversione: se il canale risulta già nello stato target (`curr_is_on == target`), non viene mai inviato un click BLE passo-passo (`finder_mesh_click`) che invertirebbe il relè fisico, ma viene usato il comando discreto idempotente Cloud (`c.switch_on`/`c.switch_off` con `LIGHT_COMMAND_SEND_GAP = 0.15s`).
  - In `_async_update_data`, protetti i dispositivi con telemetria BLE diretta attiva (`has_direct_telemetry` negli ultimi 60s) dalla sovrascrittura con lo stato Cloud in ritardo.
  - In `topology.py` (`select_best_node`), aggiunto il parametro `channel` per risolvere il nome specifico del canale sui relè dual-channel (`13.22`/`13.72`).
- **Fix Conferma Telemetrica BLE (`_pending_ble_target`) & Filtro Frame Mesh Relay (`0x4x`)**:
  - Risolto bug in `coordinator.py` (`handle_ble_device_state_update`) per cui l'aggiornamento ottimistico preventivo di `self._channel_states[key]["is_on"]` impediva l'attivazione di `change_evt.set()` alla ricezione del pacchetto BLE di conferma (`curr == is_on`), causando falsi timeout a 3.0s e doppi impulsi via Cloud Fallback.
  - Esclusi in `topology.py` i frame ripetuti di mesh (`0x4x`, `is_mesh_relay=True`, 13 byte cifrati) dalla decodifica dello stato relè e dal calcolo RSSI diretto, eliminando le false oscillazioni `ON/OFF` a 4-15ms sul relè ripetitore (`luce_corridoio`).
- **Rimozione Blocco Cieco della Telemetria in `topology.py`**:
  - Eliminata la soppressione automatica dei pacchetti durante `_tx_guard_until`: ora qualsiasi advertisement BLE valido inviato dal relè fisico (con payload >= 11 byte) viene analizzato ed emesso immediatamente, garantendo la ricezione istantanea del feedback senza perdite.
- **Rimozione Early-Return Bloccante su `light.py`**:
  - Rimossi i controlli statici `if self.is_on: return` e `if not self.is_on: return` da `async_turn_on()` e `async_turn_off()`, permettendo all'utente di forzare sempre il comando verso il dispositivo fisico in caso di disallineamento iniziale.
- **Normalizzazione Offset Byte Dimmer & Shutter**:
  - In `topology.py`, corretto l'indice di estrazione della percentuale `percent_val` per eliminare i salti anomali tra frame relay e diretti.
- **Risoluzione Fibrillazione Rele (Rimozione Multi-Proxy Broadcast su Toggle)**:
  - In `topology.py`, rimosso il broadcast multi-proxy sequenziale per `async_dispatch_click` che causava toggle ripetuti (sfarfallio rapido on/off a 300ms) sui relè fisici (13.22/13.72).
  - La selezione del nodo (`target_node`) ora utilizza sempre `select_best_node(device)` per instradare il click verso il singolo proxy ottimale, con retry su singolo nodo alternativo in caso di eccezione del servizio.
- Rimosso l'early-return con controllo statico su `switch.py` che impediva re-invii espliciti del comando se l'entità era già considerata nel medesimo stato.
- Corretto l'import asincrono mancante (`import asyncio`) in `topology.py`.

---

## [1.0.0] - 2026-10-10
- Rilascio iniziale dell'integrazione personalizzata `finder_you`.
- Client gRPC over HTTP/2 con bypass live-client e gestione automatica dei token OAuth2 IdentityServer4.
- Supporto a tapparelle (`cover`), luci/dimmer (`light`) e prese/relè smart (`switch`).
- Canale BLE Diretto Locale (Local-First Mesh Routing) tramite ESPHome Bluetooth Proxy.
