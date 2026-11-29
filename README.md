# RK9 Pairings bot (Telegram)

Ti scrive **tavolo e avversario** appena escono su RK9 i pairing di ogni turno, così al torneo non devi ricaricare la pagina insieme a tutto il padiglione.

```
🆕 Round 5 · Masters
👤 Mario Rossi
🪑 Tavolo 344
⚔️ vs Luigi Verdi [IT] · 4-0-0
📊 Il tuo record: 3-1-0
```

## Come si usa (in chat col bot)

1. Mandi il link dei pairing del torneo, es. `https://www.rk9.gg/pairings/LA001-jHlXupaysix7HO` (va bene anche il link `/tournament/…`).
2. Mandi nome e cognome come compaiono su RK9. Se ci sono omonimi, aggiungi la nazione: `Mario Rossi [IT]`.
3. Aspetti. A ogni nuovo turno ricevi un messaggio. Se i judge correggono i pairing ricevi **⚠️ Pairing aggiornato**. Se non compari più (taglio o drop), il bot te lo dice e smette di seguirti.

Comandi: `/stato`, `/storico` (tutti i turni giocati finora), `/stop` (ti mostra l'elenco numerato e aspetta il numero di chi togliere, oppure `tutti`; vanno bene anche `/stop 2` e `/stop 1 3`), `/annulla`, `/help`.
Puoi seguire anche gli amici, fino a 5 giocatori per chat.

Per provarlo subito usa un torneo già finito: mandi link e nome e ricevi lo storico completo.

## Perché non soffre del sovraffollamento

- Il bot non aspetta l'annuncio al megafono. Ogni 20 s chiede a RK9 il round successivo (`?pod=2&rnd=N+1`). Finché il round non esce, la risposta è **vuota (0 byte)**. Appena compare, trova il tuo tavolo e ti scrive, di solito prima che parta la ressa.
- Gira su GitHub, non sulla rete del padiglione. A te arriva solo un messaggio Telegram di poche centinaia di byte, contro i ~650 KB della pagina RK9 con i suoi CSS e JS.
- Un round già concluso non cambia più, quindi viene scaricato una volta sola e poi tenuto in cache.

## Più persone insieme

Il bot è **un solo programma** che serve tutte le chat: non si crea un'istanza per ogni chat.
- Ogni chat ha la sua conversazione in corso (link → nome) e le sue iscrizioni. Due persone che scrivono nello stesso momento non si pestano i piedi: i messaggi vengono gestiti uno alla volta, ognuno nella sua chat.
- Se 50 persone seguono lo stesso torneo, RK9 riceve **le stesse richieste che con 1**. Il round viene scaricato una volta sola e poi parte un messaggio per ciascuno.
- I messaggi partono uno dopo l'altro (circa 0,1-0,3 s l'uno). Con qualche decina di persone arrivano tutti entro pochi secondi, con qualche centinaio gli ultimi aspettano 20-30 s.
- Il bot è **aperto a chiunque** lo trovi su Telegram (username del bot). Se lo vuoi solo per te e gli amici, si può limitare a una lista di utenti.

## Setup (10 minuti)

1. **Crea il bot**: su Telegram scrivi a [@BotFather](https://t.me/BotFather), poi `/newbot`, scegli nome e username e copia il **token**.
   Facoltativo: `/setcommands` e incolla
   ```
   stato - chi stai seguendo
   storico - tutti i turni giocati finora
   stop - smetti di seguire
   annulla - annulla l'inserimento in corso
   help - istruzioni
   ```
2. **Secrets su GitHub** (*Settings → Secrets and variables → Actions → Secrets*):

   | Secret | Cosa |
   |---|---|
   | `TELEGRAM_BOT_TOKEN` | il token di BotFather |
   | `STATE_KEY` | una stringa casuale lunga, es. l'output di `python3 -c "import secrets; print(secrets.token_urlsafe(32))"` |

3. *Actions → Pairings bot → Run workflow*, nel campo **giorni** per quanti giorni deve restare sempre acceso (default 3).
4. Scrivi `/start` al bot.

### Come gira su GitHub Actions

- **Sempre acceso (a mano)**: *Run workflow* con `giorni = N`. Il bot resta in ascolto per N giorni e risponde subito, come con un webhook. Un job dura al massimo 6 ore: a ~5h35 il bot esce e **si rilancia da solo** (circa un minuto di pausa, i messaggi arrivati nel frattempo non si perdono). Con `giorni = 0` torna automatico.
- **Durante un torneo (automatico)**: se qualcuno segue un torneo, da 3 ore prima dell'inizio a 4 giorni dopo (la data la legge da RK9) il bot resta acceso da solo, controlla RK9 ogni 20 s e si rilancia come sopra. **Al torneo non devi toccare niente**: basta essersi iscritti prima.
- **Fuori da tutto questo** c'è solo il cron ogni 10 minuti: ogni run risponde ai messaggi arrivati, resta acceso 10 minuti se qualcuno sta scrivendo, poi esce. Quindi può metterci 10-20 minuti a rispondere.
- **Stato**: le iscrizioni (chat id, nomi, ultimo round) stanno nel branch `bot-state`, in un file **cifrato** con `STATE_KEY`. Il branch ha un solo commit, sovrascritto a ogni salvataggio. Se cambi `STATE_KEY` il bot si ferma con un errore invece di cancellare le iscrizioni. Per ripartire da zero cancella il branch `bot-state`.
- **Privacy**: i log delle Actions di un repo pubblico sono pubblici, quindi il bot non stampa mai nomi, chat o messaggi, solo l'id del torneo (pubblico) e dei conteggi.

### Da sapere

- I termini di GitHub Actions escludono gli usi "non legati al progetto", tra cui il *serverless computing*. Un bot che gira sulle Actions sta in zona grigia: usa il *sempre acceso* nei giorni attorno al torneo, non per mesi di fila. In alternativa puoi farlo girare su un PC o un Raspberry (vedi sotto): il codice è lo stesso.
- GitHub disattiva i workflow schedulati dei repo pubblici dopo **60 giorni senza attività**. Prima del torneo controlla che *Pairings bot* sia ancora attivo in *Actions*: se non lo è, basta un clic su *Enable workflow* o un commit qualsiasi.
- Telegram consegna i messaggi a **una sola istanza** del bot. Se lo lanci in locale, disattiva prima il workflow.

## In locale (PC, Raspberry, …)

```bash
pip install -r requirements.txt
TELEGRAM_BOT_TOKEN=123:abc python bot.py      # stato in state.local.json
```

Senza `EXIT_WHEN_IDLE` resta acceso per sempre e risponde subito. Variabili: `POLL_SEC` (default 20), `STATE_FILE`.

Solo lo storico, da terminale e senza Telegram:

```bash
python rk9.py https://www.rk9.gg/pairings/LA001-jHlXupaysix7HO "Nome Cognome"
```

## File

| File | Cosa fa |
|---|---|
| `rk9.py` | legge RK9: pagina pairing (titolo, data, divisioni), round (`?pod=&rnd=`), roster; CLI per lo storico |
| `bot.py` | il bot: conversazione, polling dei round, notifiche, correzioni, storico |
| `store.py` | stato su file JSON (locale) o cifrato nel branch `bot-state` (GitHub) |
| `test_bot.py` | test senza rete: `python -m unittest -v` |
