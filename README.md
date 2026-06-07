# MasterDebt

Webapp Flask per la gestione delle rateizzazioni fiscali (AdER, INPS, ecc.).  
Ottimizzata per import da Apple Numbers (esportato come CSV).

## Funzionalità

- Dashboard per azienda con totali debito e rata mensile
- Riepilogo rateizzazioni aziendali (vista tipo immagine 3)
- Dettaglio cartella con piano ammortamento e avanzamento pagamenti
- Registrazione pagamenti singole rate
- Rilevamento automatico stato PIANO OK / DECADUTO (≥5 rate scadute)
- Import CSV da Numbers con generazione automatica piano rate

## Avvio locale

```bash
pip install -r requirements.txt
python app.py
```

Apri: http://localhost:5000

## Deploy su Railway

1. Crea repo GitHub e fai push di questa cartella
2. Su Railway: **New Project → Deploy from GitHub repo**
3. Seleziona il repo
4. Aggiungi variabile d'ambiente:
   - `SECRET_KEY` = una stringa casuale lunga
   - `DB_PATH` = `/data/masterdebt.db`  ← usa Volume Railway per persistenza
5. Aggiungi un **Volume** Railway montato su `/data`
6. Railway rileva automaticamente il `Procfile` e parte

## Import da Numbers

1. Apri il tuo foglio Numbers
2. **File → Esporta in → CSV...**  
3. Codifica UTF-8, separatore decimale **virgola**
4. Il separatore di campo deve essere **punto e virgola** (`;`)
   - Se Numbers usa la virgola come separatore di campo: apri il `.csv` in TextEdit  
     e fai Find&Replace: `,` → `;` (attenzione agli importi — usa la funzione "solo interi separatori")
5. Carica su MasterDebt → Import CSV

### Colonne obbligatorie
- `Azienda`
- `N. Cartello / avviso`
- `Ente Creditore`

### Colonne per piano rate automatico
- `N. Rate` (es. `6`)
- `Importo Rata` (es. `1919,00`)
- `Prima Rata` (es. `15/11/2025`)

Scarica il template CSV dalla pagina Import della webapp.

## Struttura DB

- **aziende** — anagrafica aziende
- **cartelle** — cartelle/avvisi esattoriali
- **rateizzazioni** — piani di rateizzazione
- **rate** — singole rate con stato pagamento
- **tributi_cartella** — ripartizione tributi per cartella
