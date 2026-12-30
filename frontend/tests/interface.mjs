// Test de l'interface réelle : application construite, servie par son serveur, dans un vrai navigateur.
// Base jetable, données de démonstration. Tout écran en erreur, toute requête refusée ou bloquée fait échouer le test.
// Usage : npm run build && node tests/interface.mjs   (Playwright local, ou indiqué par NODE_PATH)
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { existsSync, mkdtempSync, rmSync } from 'node:fs'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const { chromium } = await import('playwright').catch(() => createRequire(import.meta.url)('playwright'))
const root = join(dirname(fileURLToPath(import.meta.url)), '../..')
const venv = join(root, 'backend/.venv/bin/python')
const python = process.env.PYTHON || (existsSync(venv) ? venv : 'python')
const port = process.env.PORT || '18473'
const base = `http://127.0.0.1:${port}`
// Comme dans l'application installée : sans la clé de ce lancement, le moteur ne donne rien
const key = 'cle-de-ce-lancement'
const withoutKey = fetch
globalThis.fetch = (url, options = {}) => withoutKey(url, { ...options, headers: { ...options.headers, Cookie: `zlcompta_poste=${key}` } })
const data = mkdtempSync(join(tmpdir(), 'zlcompta_ui_'))

const server = spawn(python, ['server_entry.py'], {
  cwd: join(root, 'backend'),
  env: {
    ...process.env,
    ZLCOMPTA_PORT: port,
    ZLCOMPTA_DATA_DIR: data,
    ZLCOMPTA_LAUNCH_KEY: key,
    ZLCOMPTA_STATIC_DIR: process.env.DIST || join(root, 'frontend/dist'),
  },
  stdio: ['ignore', 'ignore', 'inherit'],
})
let browser
const problems = []

async function step(name, action) {
  const before = problems.length
  try {
    await action()
    assert.deepEqual(problems.slice(before), [], 'erreurs relevées dans la page')
    console.log(`  ✓ ${name}`)
  } catch (e) {
    process.exitCode = 1
    console.error(`  ✗ ${name}\n    ${String(e.message).split('\n').slice(0, 12).join('\n    ')}`)
  }
}

try {
  for (let i = 0; ; i++) {
    if (await fetch(`${base}/api/health`).then((r) => r.ok, () => false)) break
    assert(i < 120, 'le serveur ne répond pas')
    await new Promise((r) => setTimeout(r, 250))
  }
  assert.equal((await withoutKey(`${base}/api/companies`)).status, 403)
  assert.equal((await fetch(`${base}/api/system/seed-demo`, { method: 'POST' })).status, 200)

  browser = await chromium.launch({ executablePath: process.env.CHROMIUM || undefined })
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, locale: 'fr-FR' })
  page.setDefaultTimeout(8000)
  const pending = new Set()
  page.on('request', (r) => {
    // Recharger la page abandonne ses requêtes, parfois sans que le navigateur annonce leur fin
    if (r.isNavigationRequest() && r.frame() === page.mainFrame()) pending.clear()
    pending.add(r)
  })
  for (const end of ['requestfinished', 'requestfailed']) page.on(end, (r) => pending.delete(r))
  // « networkidle » n'attend plus rien une fois la page chargée : on suit les requêtes
  const settle = async () => {
    for (let quiet = 0, i = 0; quiet < 6; i++) {
      assert(i < 200, 'la page charge sans fin')
      quiet = pending.size > 0 ? 0 : quiet + 1
      await page.waitForTimeout(50)
    }
  }
  page.on('pageerror', (e) => problems.push(`erreur : ${e.message}`))
  page.on('console', (m) => m.type() === 'error' && !/Failed to load resource/.test(m.text()) && problems.push(`console : ${m.text().slice(0, 300)}`))
  page.on('response', (r) => r.status() >= 400 && problems.push(`${r.status()} ${r.request().method()} ${r.url()}`))
  page.on('dialog', (d) => d.accept())
  // L'application ne doit rien charger depuis Internet
  page.on('request', (r) => /^https?:/.test(r.url()) && !r.url().startsWith(base) && problems.push(`requête extérieure : ${r.url()}`))

  const open = async (label) => {
    await page.getByRole('button', { name: label, exact: true }).first().click()
    await settle()
  }
  const main = page.locator('main')
  await page.goto(`${base}/ouvrir?cle=${key}`, { waitUntil: 'networkidle' })

  // L'exercice le plus récent de la démonstration est vide : on ouvre celui qui contient des écritures
  const openYear = async () => {
    const year = page.getByLabel('Exercice', { exact: true })
    await year.selectOption(await year.locator('option', { hasText: '2025' }).first().getAttribute('value'))
    await settle()
  }
  await openYear()

  const screens = [
    'Portefeuille Cabinet', 'Cockpit Financier', 'Fiche Client (Dossier)', 'Espace Client & Pièces', 'CRM Cabinet & Pipeline', 'Temps passés', 'Tiers, Factures & Âgée',
    'Saisie & Journaux', 'OCR Factures & GED', 'Banque & Règles', 'Balance N/N-1 & Grand Livre', 'Immobilisations & 5 PDF',
    'Emprunts, Analytique & Budget', 'Révision, TVA & Cut-Off', 'Bilan, CR, Clôture & FEC', 'Juridique annuel', 'Liasse, Plaquette & EDI',
    'Factur-X PDF/A-3', 'NDF/IK, Devises, Conso & LAB', 'Benford & Chaîne PAF', 'Clôture Continue & Cash', 'Carbone & Bilan CARE',
    'Veille réglementaire',
  ]
  for (const label of screens) {
    await step(`Écran « ${label} »`, async () => {
      await open(label)
      assert((await main.innerText()).trim().length > 80, 'écran vide')
    })
  }

  await step('Une erreur d’affichage laisse un message, et le reste de l’application', async () => {
    const before = problems.length
    await page.route('**/api/time/**', (r) => r.fulfill({ json: 'réponse inattendue' }))
    await open('Temps passés')
    await main.getByRole('alert').getByText('Cet écran ne peut pas s’afficher').waitFor()
    if (process.env.SHOTS) await page.screenshot({ path: join(process.env.SHOTS, 'erreur.png') })
    await page.unroute('**/api/time/**')
    await open('Cockpit Financier')
    assert.equal(await main.getByText('Cet écran ne peut pas s’afficher').count(), 0)
    problems.length = before // l'erreur est voulue
  })

  await step('Une sauvegarde en échec se voit en haut de l’écran', async () => {
    const text = 'La sauvegarde automatique a échoué : le disque est plein.'
    await page.route('**/api/system/alerts', (r) => r.fulfill({ json: { alerts: [{ code: 'sauvegarde', text }] } }))
    await page.reload({ waitUntil: 'networkidle' })
    await main.getByText(text).waitFor()
    if (process.env.SHOTS) await page.screenshot({ path: join(process.env.SHOTS, 'alerte.png') })
    await main.getByRole('button', { name: 'Ouvrir les sauvegardes' }).click()
    await page.getByText('Sauvegarde, Restauration & Base de données').waitFor()
    await page.unroute('**/api/system/alerts')
    await page.reload({ waitUntil: 'networkidle' })
    assert.equal(await main.getByText(text).count(), 0)
    await openYear()
  })

  await step('Temps passés : saisie, modification et suivi', async () => {
    await open('Temps passés')
    await main.getByLabel(/^Durée/).fill('1h30')
    await main.getByLabel('Commentaire', { exact: true }).fill('Essai de saisie')
    await main.getByRole('button', { name: 'Ajouter', exact: true }).click()
    const row = main.locator('tbody tr', { hasText: 'Essai de saisie' })
    await row.getByText('1 h 30').waitFor()
    await row.getByRole('button', { name: 'Modifier' }).click()
    await main.getByLabel(/^Durée/).fill('0,75')
    await main.getByRole('button', { name: 'Enregistrer', exact: true }).click()
    await row.getByText('45 min').waitFor()
    await main.getByRole('tab', { name: 'Suivi et rentabilité' }).click()
    await main.getByText('Rentabilité par dossier').waitFor()
    await main.getByText('45 min').first().waitFor()
    await main.getByRole('tab', { name: 'Réglages' }).click()
    await main.getByLabel('Taux horaire par défaut (€ HT)').fill('87,50')
    await main.getByRole('button', { name: 'Enregistrer', exact: true }).click()
    await main.getByText('Réglages enregistrés.').waitFor()
    await main.getByRole('tab', { name: 'Saisie' }).click()
    await row.getByRole('button', { name: 'Supprimer' }).click()
    await main.getByText('Aucun temps saisi cette semaine.').waitFor()
  })

  await step('DAS2 : bénéficiaire ajouté, complété puis fichier généré', async () => {
    await open('Liasse, Plaquette & EDI')
    await main.getByRole('button', { name: 'DAS2 & IFU', exact: true }).click()
    await main.getByRole('button', { name: 'Ajouter un bénéficiaire' }).click()
    const sheet = page.getByRole('dialog')
    await sheet.getByLabel('Raison sociale').fill('Cabinet Essai')
    await sheet.getByLabel('Honoraires et vacations').fill('3 000,40')
    await sheet.getByRole('button', { name: 'Enregistrer', exact: true }).click()
    await main.getByText('Code postal et ville à compléter.').waitFor()
    assert(await main.getByRole('button', { name: 'Télécharger le fichier compressé' }).isDisabled(), 'fichier proposé malgré une fiche incomplète')
    await main.getByRole('button', { name: 'Ouvrir la fiche de Cabinet Essai' }).click()
    await sheet.getByLabel('Code postal').fill('75002')
    await sheet.getByLabel('Ville').fill('Paris')
    await sheet.getByRole('button', { name: 'Enregistrer', exact: true }).click()
    await main.getByText('Prêt', { exact: true }).waitFor()
    await main.getByRole('tab', { name: 'IFU, dividendes et intérêts' }).click()
    await main.getByText('Aucun bénéficiaire à déclarer').waitFor()
  })

  await step('GED : une date non lue reste vide et se saisit d’après la pièce', async () => {
    await open('OCR Factures & GED')
    const invoice = ['Scierie du Nord', 'SIREN 552 100 554', 'Facture N° F-2041', 'Date de facture 0310312025', 'Total HT 1 840,00 EUR', 'TVA 20 % 368,00 EUR', 'Total TTC 2 208,00 EUR'].join('\n')
    await main.locator('input[type=file]').first().setInputFiles({ name: 'sans-date.txt', mimeType: 'text/plain', buffer: Buffer.from(invoice) })
    const row = main.locator('tbody tr', { hasText: 'sans-date.txt' })
    await row.getByText('Date à saisir').waitFor()
    const waiting = async (label) => Number((await main.getByRole('button', { name: new RegExp(`^${label}\\s*\\d+$`) }).innerText()).match(/\d+/)[0])
    assert.deepEqual([await waiting('Toutes'), await waiting('Achats')], [1, 1])
    await row.locator('td').first().click()
    await main.getByRole('button', { name: /^Comptabiliser la sélection/ }).click()
    await main.getByText(/sans-date\.txt : Date de la facture non lue/).waitFor()
    assert.equal(await main.getByText(/facture\(s\) comptabilisée\(s\)/).count(), 0, 'succès annoncé à tort')
    await settle()
    await row.getByText('sans-date.txt').click()
    const day = page.getByLabel('Date', { exact: true })
    assert.equal(await day.inputValue(), '')
    if (process.env.SHOTS) await page.screenshot({ path: join(process.env.SHOTS, 'ged-date.png') })
    await page.getByRole('button', { name: 'Enregistrer en brouillard' }).click()
    await page.getByText('Saisissez la date de la facture.').waitFor()
    await day.fill('2025-03-03')
    await page.getByRole('button', { name: 'Enregistrer en brouillard' }).click()
    await main.getByRole('button', { name: /^Rattachée/ }).click()
    await row.getByText('Rattachée').waitFor()
    assert.equal(await main.getByText(/Date de la facture non lue/).count(), 0, 'erreur corrigée toujours affichée')
    assert.deepEqual([await waiting('Toutes'), await waiting('Achats'), await waiting('Rattachée')], [0, 0, 1], 'une pièce rattachée compte encore dans sa catégorie')
    if (process.env.SHOTS) await page.screenshot({ path: join(process.env.SHOTS, 'ged-compteurs.png') })
    await page.reload({ waitUntil: 'networkidle' })
    await openYear()
  })

  await step('GED : une pièce non lue est annoncée comme telle, reste visible et ne pré-remplit rien', async () => {
    await open('OCR Factures & GED')
    const blank = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==', 'base64')
    await main.locator('input[type=file]').first().setInputFiles({ name: 'scan-0001.png', mimeType: 'image/png', buffer: blank })
    await main.getByText(/scan-0001\.png » déposée\. Pièce non lue/).waitFor()
    await main.locator('tbody tr', { hasText: 'scan-0001.png' }).getByText('scan-0001.png').click()
    await page.getByText(/^Pièce non lue/).last().waitFor()
    assert.equal(await page.getByText(/Pré-rempli automatiquement/).count(), 0, 'pré-remplissage annoncé à tort')
    await page.reload({ waitUntil: 'networkidle' })
    await openYear()
  })

  await step('Facturation : lignes à deux taux, acompte, solde et abonnement', async () => {
    await open('Tiers, Factures & Âgée')
    await main.getByRole('button', { name: 'Devis / Factures / Avoirs' }).click()
    const line = async (n, text, quantity, price, rate) => {
      await main.getByLabel(`Désignation, ligne ${n}`).fill(text)
      await main.getByLabel(`Quantité, ligne ${n}`).fill(quantity)
      await main.getByLabel(`Prix unitaire HT, ligne ${n}`).fill(price)
      await main.getByLabel(`TVA, ligne ${n}`).selectOption(rate)
    }
    await main.getByLabel('Client', { exact: true }).selectOption({ index: 0 })
    await main.getByLabel(/^Objet/).fill('Essai multi-lignes')
    await line(1, 'Pose', '3', '333,33', '20')
    await main.getByRole('button', { name: 'Ajouter une ligne' }).click()
    await line(2, 'Fournitures', '1', '500', '10')
    await main.getByText(/1[\s\u202f\u00a0]749,99/).waitFor() // 999,99 + 200,00 + 500,00 + 50,00
    await main.getByRole('button', { name: 'Créer le devis' }).click()
    const quote = main.locator('tbody tr', { hasText: 'Essai multi-lignes' }).filter({ hasText: 'DEV-' }).first()
    await quote.getByRole('button', { name: 'Acompte' }).click()
    await main.getByRole('button', { name: 'Émettre l’acompte' }).click()
    await main.getByText(/Facture d'acompte FAC-\S+ émise/).waitFor()
    await quote.getByRole('button', { name: 'Facturer le solde' }).click()
    await main.getByText(/Facture de solde FAC-\S+ émise/).waitFor()

    await main.getByRole('button', { name: 'Abonnements' }).click()
    await main.getByRole('button', { name: 'Nouvel abonnement' }).click()
    await main.getByLabel('Nom de l’abonnement').fill('Essai abonnement')
    await line(1, 'Maintenance', '1', '100', '20')
    await main.getByRole('button', { name: 'Enregistrer', exact: true }).click()
    const sub = main.locator('tbody tr', { hasText: 'Essai abonnement' })
    await sub.getByText('1 à émettre').waitFor()
    await sub.getByRole('button', { name: 'Suspendre' }).click()
    await sub.getByText('Suspendu').waitFor()
    await sub.getByRole('button', { name: 'Reprendre' }).click()
    await sub.getByText('Actif').waitFor()
    await sub.getByRole('button', { name: 'Supprimer' }).click()
    await main.getByText(/Aucun abonnement/).waitFor()
  })

  await step('Juridique annuel : saisie, contrôles et document', async () => {
    await open('Juridique annuel')
    await main.getByLabel('Date de la décision').fill('2026-05-20')
    await main.getByLabel('Conventions avec les dirigeants ou associés').selectOption('NEANT')
    await main.getByLabel(/^Dépenses somptuaires/).fill('0')
    await main.getByRole('button', { name: 'Enregistrer', exact: true }).click()
    await main.getByText('Enregistré.').waitFor()
    assert.equal(await main.getByText(/Dites s'il existe des conventions/).count(), 0)
    const [file] = await Promise.all([page.waitForEvent('download'), main.getByRole('button', { name: /^Word/ }).last().click()])
    assert.match(file.suggestedFilename(), /\.docx$/)
    await main.getByRole('tab', { name: 'Tous les dossiers' }).click()
    await main.getByText('Prochaine étape').waitFor()
  })

  await step('Import de la paie : colonnes indiquées, compte à créer, puis doublon refusé', async () => {
    await open('Révision, TVA & Cut-Off')
    await main.getByRole('button', { name: 'Imports & Lettrage' }).click()
    const panel = main.getByRole('region', { name: 'Import des écritures de paie' })
    const file = (body) => ({ name: 'paie.csv', mimeType: 'text/csv', buffer: Buffer.from(body) })
    const input = panel.locator('input[type=file]')
    // Titres inconnus : l'utilisateur désigne les colonnes, retenues la fois suivante
    await input.setInputFiles(file('Q;K;L;X;Y;Z\n30/11/2025;641190;Bruts;1000,00;;500,00\n30/11/2025;421000;Nets;;1000,00;-500,00\n'))
    const run = panel.getByRole('button', { name: /^Importer l'écriture en brouillard/ })
    await panel.getByText(/Colonnes non reconnues/).waitFor()
    assert(await run.isDisabled())
    for (const [name, index] of [['Ligne des titres (0 si aucune)', null], ['Compte', '1'], ['Débit', '3'], ['Crédit', '4'], ['Date', '0'], ['Libellé', '2']]) {
      const control = panel.getByLabel(name, { exact: true })
      index === null ? await control.fill('1') : await control.selectOption(index)
      await settle()
    }
    await panel.getByText('à créer', { exact: true }).waitFor()
    await panel.getByRole('button', { name: /et créer 1 compte$/ }).click()
    await panel.getByRole('status').getByText(/Écriture de paie importée en brouillard/).waitFor()
    await input.setInputFiles(file('Q;K;L;X;Y;Z\n30/11/2025;641190;Bruts;1000,00;;500,00\n30/11/2025;421000;Nets;;1000,00;-500,00\n'))
    await panel.getByText(/déjà enregistrée/).waitFor()
    await panel.getByText(/Colonnes reprises de votre dernier import/).waitFor()
    assert(await run.isDisabled())
    // Texte sans séparateur : l'utilisateur donne les positions, en centimes
    await input.setInputFiles({ ...file('PAI30112025641000D000000100050\nPAI30112025421000C000000100050\n'), name: 'paie.txt' })
    await panel.getByText(/où commence chaque colonne/).waitFor()
    await panel.getByLabel(/^Début de chaque colonne/).fill('1 4 12 18 19')
    await panel.getByLabel(/^Début de chaque colonne/).press('Enter')
    await panel.getByText(/colonnes sont déduites/).waitFor()
    await panel.getByLabel('Montants écrits en centimes, sans virgule').check()
    await panel.getByText(/^1\s000,50\s€$/).first().waitFor()
    // Texte à largeur fixe, sans aucun réglage
    const quadra = (account, sense) => `M${account.padEnd(8)}OD000301125 ${'Paie'.padEnd(20)}${sense}+000000120000`
    await input.setInputFiles({ ...file([quadra('641000', 'D'), quadra('421000', 'C')].join('\r\n')), name: 'paie.txt' })
    await panel.getByText('format Quadra (ASCII)').waitFor()
    await run.click()
    await panel.getByRole('status').getByText(/Écriture de paie importée en brouillard/).waitFor()
    await settle()
  })

  await step('Import TXT et CSV : colonnes absentes complétées, en immobilisations puis en banque', async () => {
    const file = (name, body) => ({ name, mimeType: 'text/plain', buffer: Buffer.from(body) })
    await open('Immobilisations & 5 PDF')
    await main.locator('input[type=file][accept*=".xls"]').setInputFiles(file('immos.txt', 'Fournisseur;Libellé;N° facture;Valeur;TVA\nLDLC;Serveur de test;F-12;3000,00;600,00\n'))
    let panel = main.getByRole('region', { name: 'Import des immobilisations' })
    const run = () => panel.getByRole('button', { name: /^Importer \d/ })
    await panel.getByText(/sans date : indiquez/).waitFor()
    assert(await run().isDisabled(), 'une date ne s’invente pas')
    assert.match(await panel.getByRole('region', { name: 'Colonnes retirées' }).innerText(), /3 colonnes retirées[^]*Fournisseur[^]*N° facture[^]*TVA/)
    await panel.getByLabel("Compte d'immobilisation par défaut").fill('205000')
    await panel.getByLabel("Compte d'immobilisation par défaut").press('Enter')
    await panel.getByRole('cell', { name: '205000' }).waitFor()
    await panel.getByLabel('Date de mise en service par défaut').fill('2025-02-01')
    await panel.getByLabel('Date de mise en service par défaut').press('Enter')
    await panel.getByRole('cell', { name: '01/02/2025' }).waitFor()
    if (process.env.CAPTURES) await panel.screenshot({ path: join(process.env.CAPTURES, 'immobilisations.png') })
    await run().click()
    await main.getByText(/1 bien\(s\) créé\(s\)/).waitFor()

    await open('Banque & Règles')
    await main.getByRole('button', { name: /^Passerelles & Imports/ }).click()
    const input = main.locator('input[type=file][accept*=".ofx"]')
    await input.setInputFiles(file('releve.txt', 'Réf;Somme\nA1;-42,00\nA2;100,00\n'))
    panel = main.getByRole('region', { name: 'Import du relevé' })
    await panel.getByText(/Montants non reconnus/).waitFor()
    // Serveur lent : un second réglage ne doit pas effacer le premier, encore en cours
    await page.route('**/preview-statement*', async (route) => {
      await new Promise((r) => setTimeout(r, 400))
      await route.continue()
    })
    await panel.getByLabel('Montant (si une seule colonne)', { exact: true }).selectOption('1')
    await panel.getByLabel('Ligne des titres (0 si aucune)').fill('1')
    await panel.getByText(/2 opération\(s\) sans date/).waitFor()
    await panel.getByLabel('Date par défaut').fill('2025-11-30')
    await panel.getByLabel('Date par défaut').press('Enter')
    await panel.getByRole('cell', { name: '30/11/2025' }).first().waitFor()
    if (process.env.CAPTURES) await panel.screenshot({ path: join(process.env.CAPTURES, 'banque.png') })
    await run().click()
    await main.getByText(/2 ligne\(s\) ajoutée\(s\)/).waitFor()
    await page.unroute('**/preview-statement*')
    // Un format bancaire normalisé s'importe sans passer par les colonnes
    await input.setInputFiles(file('releve.txt', 'OFXHEADER:100\n<OFX><STMTTRN><DTPOSTED>20251115<TRNAMT>10.00<NAME>VIR OFX</STMTTRN></OFX>'))
    await main.getByText(/1 ligne\(s\) ajoutée\(s\)/).waitFor()
    await settle()
  })

  await step('Virements fournisseurs : IBAN, fichier et annulation', async () => {
    await open('Tiers, Factures & Âgée')
    await main.getByRole('button', { name: 'Virements fournisseurs' }).click()
    const row = main.locator('tbody tr', { hasText: 'IBAN manquant' }).first()
    await row.getByRole('button', { name: /^Modifier l'IBAN/ }).click()
    const supplier = (await row.locator('.font-semibold').first().innerText()).trim()
    await main.getByLabel('IBAN', { exact: true }).fill('FR76 3000 6000 0112 3456 7890 189')
    await main.getByRole('button', { name: 'Enregistrer', exact: true }).click()
    await main.getByRole('checkbox', { name: `Payer ${supplier}` }).first().check()
    const generate = main.getByRole('button', { name: 'Générer le fichier' })
    assert(await generate.isDisabled(), 'un nouvel IBAN doit être confirmé')
    await main.getByLabel(/^J'ai vérifié les points signalés/).check()
    const file = page.waitForEvent('download')
    await generate.click()
    assert.match((await file).suggestedFilename(), /^virements-ZL.*\.xml$/)
    await main.getByText(/^Fichier prêt : 1 virement/).waitFor()
    await main.locator('summary').first().click()
    await main.getByRole('button', { name: 'Annuler le fichier' }).click()
    await main.locator('summary', { hasText: 'Annulé' }).waitFor()
  })

  await step('Journal : recherche, filtre et ouverture d’une écriture', async () => {
    await open('Saisie & Journaux')
    const rows = main.locator('tbody tr')
    const count = await rows.count()
    assert(count > 1, 'journal vide')
    const search = main.getByPlaceholder('Pièce, libellé, compte, montant…')
    await search.fill('zzz introuvable')
    await main.getByText('Aucune écriture ne correspond aux filtres sélectionnés.').waitFor()
    await search.fill('')
    await page.waitForFunction((n) => document.querySelectorAll('main tbody tr').length === n, count)
    await rows.first().click()
    await page.locator('.fixed th:visible, .fixed label:visible').first().waitFor()
  })

  await step('Écriture modifiée par un collègue : rien n’est écrasé sans le dire', async () => {
    await page.reload({ waitUntil: 'networkidle' })
    await openYear()
    await open('Saisie & Journaux')
    const [company] = await fetch(`${base}/api/companies`).then((r) => r.json())
    const year = company.fiscal_years.find((y) => y.millesime === 2025)
    const entries = `${base}/api/companies/${company.id}/entries`
    const line = (account_num, debit, credit) => ({ account_num, line_label: 'Essai', debit, credit })
    const draft = {
      fiscal_year_id: year.id, journal_code: 'OD', ecriture_date: '2025-12-31', piece_ref: 'DEUX', label: 'Origine',
      lines: [line('616000', 10, 0), line('512000', 0, 10)],
    }
    const send = (url, method, body) => fetch(url, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then((r) => r.json())
    const { id } = await send(entries, 'POST', draft)
    const read = () => fetch(`${entries}/${id}`).then((r) => r.json())
    const search = main.getByPlaceholder('Pièce, libellé, compte, montant…')
    await search.fill('DEUX')
    await main.locator('tbody tr', { hasText: 'Origine' }).first().click()
    const editor = page.locator('.fixed', { hasText: 'DEUX' }).first()
    const label = editor.locator('input[value="Origine"]').first()
    await label.waitFor()
    await send(`${entries}/${id}`, 'PUT', { ...draft, label: 'Version du collègue' })
    await label.fill('Ma version')
    await editor.getByRole('button', { name: /^Enregistrer/ }).first().click()
    await editor.getByText(/a été modifiée entre-temps/).waitFor()
    problems.splice(0, problems.length, ...problems.filter((p) => !p.startsWith('409 PUT'))) // refus attendu
    assert.equal((await read()).label, 'Version du collègue')
    await editor.getByRole('button', { name: 'Ouvrir la version actuelle' }).click()
    await editor.locator('input[value="Version du collègue"]').first().fill('Version commune')
    await editor.getByRole('button', { name: /^Enregistrer/ }).first().click()
    await editor.waitFor({ state: 'detached' })
    assert.equal((await read()).label, 'Version commune')
    await page.reload({ waitUntil: 'networkidle' })
  })

  await step('Saisie en mode pièce : les écritures du mois s’affichent', async () => {
    await page.reload({ waitUntil: 'networkidle' })
    await openYear()
    await open('Saisie & Journaux')
    const answer = page.waitForResponse((r) => r.url().includes('/entries/page') && r.url().includes('limit=5000'))
    await main.getByRole('button', { name: 'Saisie pièce' }).click()
    assert.equal((await answer).status(), 200)
    await page.reload({ waitUntil: 'networkidle' })
  })

  await step('Grand livre : lecture et recherche', async () => {
    await openYear()
    await open('Balance N/N-1 & Grand Livre')
    await main.getByRole('button', { name: 'Grand Livre & Lettrage' }).click()
    await main.getByText('Solde :').first().waitFor()
    await main.locator('input[type=text], input[type=search], input:not([type])').first().fill('zzz introuvable')
    await main.getByText('Aucun mouvement ne correspond.').waitFor()
  })

  await step('IA en ligne : l’accord est demandé, et non coché d’avance', async () => {
    // Comme sur un poste sans IA locale, même si celui qui lance le test en a une
    await page.route('**/api/ai/models/discover', (r) => r.fulfill({ json: { connected: false, models: [], message: 'Aucune IA locale' } }))
    await page.reload({ waitUntil: 'networkidle' })
    await page.getByTitle("Ouvrir l'Agent IA multi-modules (Cloud & Local)").click()
    await page.getByRole('button', { name: /Fournisseurs|Configuration|Modèle/ }).first().click()
    await page.locator('input[value^="http"]').first().fill('https://ia.exemple.test/v1')
    const agreement = page.getByLabel(/J’accepte d’envoyer des données à ia\.exemple\.test/)
    assert.equal(await agreement.isChecked(), false)
    await page.locator('input[value^="http"]').first().fill('http://127.0.0.1:11434')
    await agreement.waitFor({ state: 'detached' })
    await page.reload({ waitUntil: 'networkidle' })
  })

  await step('Agent IA : les missions attendent la validation', async () => {
    await openYear()
    await page.getByTitle("Ouvrir l'Agent IA multi-modules (Cloud & Local)").click()
    await page.getByRole('button', { name: 'Lettrer clients et fournisseurs' }).click()
    const card = page.getByRole('region', { name: /^Lettrage 411 et 401/ })
    await card.getByText('À valider').waitFor()
    await card.getByRole('button', { name: /^Lettrer la sélection/ }).click()
    await card.getByRole('status').getByText(/groupes? lettrés?.*Soldes des comptes inchangés/).waitFor()
    await page.getByPlaceholder(/Demandez une analyse/).fill('Pointe la banque')
    await page.getByPlaceholder(/Demandez une analyse/).press('Enter')
    await page.getByLabel('Solde du relevé').fill('1 000,00')
    await page.getByRole('button', { name: 'Analyser le pointage' }).click()
    await page.getByText(/Pointage 512\d+ au|Aucune opération bancaire n'est importée/).first().waitFor()
    await page.getByPlaceholder(/Demandez une analyse/).fill('Passe les amortissements')
    await page.getByPlaceholder(/Demandez une analyse/).press('Enter')
    const assets = page.getByRole('region', { name: /^Immobilisations et amortissements/ })
    await assets.getByText('Écriture proposée').first().waitFor()
    await assets.getByRole('button', { name: /^Enregistrer la sélection/ }).click()
    await assets.getByRole('status').getByText(/en brouillard, à relire/).waitFor()
    await page.getByPlaceholder(/Demandez une analyse/).fill('Le dossier est-il prêt à clôturer ?')
    await page.getByPlaceholder(/Demandez une analyse/).press('Enter')
    const closing = page.getByRole('region', { name: /^Contrôle avant clôture/ })
    await closing.getByText(/^Pas prêt à clôturer/).waitFor()
    await closing.getByRole('button', { name: 'Contrôle la TVA' }).click()
    await page.getByRole('region', { name: /^Contrôle de TVA/ }).getByText(/déclarations déposées reste à faire/).first().waitFor()
    await page.reload({ waitUntil: 'networkidle' })
  })

  await step('Dossier : archiver, consulter, supprimer', async () => {
    await open('Portefeuille Cabinet')
    const line = main.locator('table tbody tr').last()
    const siren = (await line.innerText()).match(/\b\d{9}\b/)[0]
    await line.getByRole('button', { name: 'Archiver' }).click()
    const archived = main.locator('section', { hasText: 'Dossiers archivés (1)' })
    await archived.getByRole('button', { name: 'Consulter' }).click()
    await main.getByText('consultation seule').waitFor()
    await open('Portefeuille Cabinet')
    await archived.getByRole('button', { name: 'Supprimer…' }).click()
    const confirm = archived.getByRole('button', { name: 'Supprimer définitivement' })
    assert(await confirm.isDisabled())
    await archived.getByRole('textbox').fill(siren)
    await archived.getByRole('checkbox').check()
    await confirm.click()
    await main.getByRole('status').waitFor()
    assert(!(await fetch(`${base}/api/companies`).then((r) => r.json())).some((c) => c.siren === siren), 'dossier toujours présent')
  })

  await step('Petit écran : la page ne déborde pas', async () => {
    await page.setViewportSize({ width: 375, height: 800 })
    await page.reload({ waitUntil: 'networkidle' })
    const [content, shown] = await page.evaluate(() => [document.documentElement.scrollWidth, window.innerWidth])
    assert(content <= shown + 1, `largeur ${content} pour ${shown}`)
  })
} finally {
  await browser?.close()
  server.kill()
  await new Promise((r) => (server.exitCode !== null ? r() : server.once('exit', r)))
  rmSync(data, { recursive: true, force: true })
}
console.log(process.exitCode ? 'Interface : des vérifications ont échoué.' : 'Interface : tout est vérifié.')
