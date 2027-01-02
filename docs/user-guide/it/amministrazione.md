# Amministrare la wiki

Un breve giro per i nuovi amministratori. Il riferimento completo è nella
[documentazione](../../README.md) (in inglese), in particolare
[funzionalità](../../features.md), [permessi](../../permissions.md) e
[sicurezza](../../security.md).

## Fiducia

Installare plugin di terze parti e importare un intero sito danno ciascuno il
controllo completo della wiki, per questo solo proprietari e superutenti possono
farlo. Gli altri amministratori gestiscono comunque tutti gli altri account e
tutti i contenuti: assegna il ruolo solo a persone a cui affideresti tutto
questo. Proprietari e superutenti sono protetti dagli altri amministratori: solo
proprietari e superutenti possono modificare un amministratore.

## L'area di amministrazione

Apri **Amministrazione** dal menu dell'account.

* **Pannello**: account in attesa di approvazione, account sospesi, traffico.
* **Utenti**: crea account, approva o rifiuta iscrizioni, cambia i ruoli,
  assegna ruoli personalizzati, cambia i permessi e l'accesso alle categorie
  di una persona in aggiunta al suo ruolo (la pagina dell'account riassume
  cosa può fare), sospendi, reimposta password, chiudi sessioni, impersona (per
  vedere la wiki come un'altra persona; viene registrato). La pagina
  **Cronologia** di un account elenca i suoi nomi utente precedenti, che
  nessun altro può prendere: da lì puoi liberarne uno quando serve a un altro
  account.
* **Richieste di accesso**: spunta **Permetti di chiedere l'accesso in
  modifica** perché chi può leggere una pagina ma non modificarla possa
  chiederlo; qui approvi o rifiuti (vedi
  [permessi](../../permissions.md#asking-for-edit-access)).
* **Codici d'invito**: codici per l'iscrizione, con numero di usi, scadenza
  e ruolo.
* **Sessioni**: tutte le sessioni attive; disconnetti tutti.
* **Impostazioni del sito**: nome, fuso orario, modalità pubblica, iscrizione
  e approvazione, modalità manutenzione, sessione unica, disconnessione
  giornaliera, protezione dai bot, caricamenti, bozze, esportazione in PDF.
* **Aspetto** e **Lingue**: colori, favicon, lingue dell'interfaccia e gli
  easter egg.
* **Plugin**: attiva e disattiva le funzioni (anche il costruttore di pagine) e
  ordina il menu App. Disattivare una funzione la nasconde ma ne conserva dati
  e impostazioni.
* **Documentazione**: aggiunge la guida integrata (completa o semplificata,
  in inglese, italiano o tedesco) come categoria di pagine.
* **Migrazione del sito**: esporta l'intera wiki oppure importane una (questo
  sostituisce tutto, account compresi).
* **Ruoli**: cosa può fare chi ha il ruolo Utente o Editor (i membri creano
  pagine, bacheche e canvas e lavorano sui propri; gli editor modificano anche
  quelli di tutti), e i ruoli personalizzati per i gruppi che hanno bisogno di
  altro.
* **Contrassegni interni**: etichette sugli account che vedono solo gli
  amministratori, per esempio per riconoscere le persone che conosci quando
  chiunque può registrarsi. Si impostano nella pagina di un account, in
  **Utenti**, dove puoi anche scrivere chi è la persona (**Nome interno**). Non
  cambiano ciò che l'account può fare.
* **Eliminazione in blocco**, **Markdown in blocco**, **Registro di
  controllo**, **Server** e le pagine delle singole funzioni (annunci, chat,
  lettura ad alta voce…).

## Buone abitudini

* Controlla regolarmente i nuovi account e l'elenco degli amministratori.
* Guarda il registro di controllo alla ricerca di azioni insolite.
* Verifica che i backup funzionino e prova ogni tanto un ripristino.
* Disattiva le funzioni che la tua wiki non usa.
* Segnala chiaramente le pagine superate, oppure nascondile.
