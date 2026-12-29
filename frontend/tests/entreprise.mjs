// Test de la version entreprise : une TPE installe ZLCompta seule, du premier lancement à la facture et à la relance.
// Base jetable et vide. Toute erreur de page, requête refusée ou requête extérieure fait échouer le test.
// Usage : npm run build && node tests/entreprise.mjs   (Playwright local, ou indiqué par NODE_PATH)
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
const port = process.env.PORT || '18494'
const base = `http://127.0.0.1:${port}`
const data = mkdtempSync(join(tmpdir(), 'zlcompta_pme_'))

const server = spawn(python, ['server_entry.py'], {
  cwd: join(root, 'backend'),
  env: { ...process.env, ZLCOMPTA_PORT: port, ZLCOMPTA_DATA_DIR: data, ZLCOMPTA_DESKTOP_CONFIG_HOME: data, ZLCOMPTA_STATIC_DIR: process.env.DIST || join(root, 'frontend/dist') },
  stdio: ['ignore', 'ignore', 'inherit'],
})
let browser
let page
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
    if (process.env.SHOTS) await page.screenshot({ path: join(process.env.SHOTS, `echec-${name.replace(/[^a-z0-9]+/gi, '-').slice(0, 40)}.png`) })
  }
}
/** Ouvre un écran et attend qu'il soit rendu avec ses données, transitions finies. */
const show = async (label) => {
  await page.locator('aside').getByRole('button', { name: label, exact: true }).click()
  await page.locator('main').getByRole('heading', { level: 1, name: label }).waitFor()
  await page.waitForLoadState('networkidle')
  await page.waitForTimeout(400)
}
const shot = async (name) => process.env.SHOTS && page.screenshot({ path: join(process.env.SHOTS, `${name}.png`), fullPage: true })

try {
  for (let i = 0; ; i++) {
    if (await fetch(`${base}/api/health`).then((r) => r.ok, () => false)) break
    assert(i < 120, 'le serveur ne répond pas')
    await new Promise((r) => setTimeout(r, 250))
  }
  browser = await chromium.launch({ executablePath: process.env.CHROMIUM || undefined })
  page = await browser.newPage({ viewport: { width: 1440, height: 900 }, locale: 'fr-FR' })
  page.setDefaultTimeout(8000)
  page.on('pageerror', (e) => problems.push(`erreur : ${e.message}`))
  page.on('console', (m) => m.type() === 'error' && !/Failed to load resource/.test(m.text()) && problems.push(`console : ${m.text().slice(0, 300)}`))
  page.on('response', (r) => r.status() >= 400 && problems.push(`${r.status()} ${r.request().method()} ${r.url()}`))
  page.on('request', (r) => /^https?:/.test(r.url()) && !r.url().startsWith(base) && problems.push(`requête extérieure : ${r.url()}`))
  let lastDialog = ''
  page.on('dialog', (d) => { lastDialog = d.message(); d.accept() })

  const main = page.locator('main')
  const menu = page.locator('aside')
  const dialog = page.getByRole('dialog')
  const open = (label) => menu.getByRole('button', { name: label, exact: true }).click()
  await page.goto(base, { waitUntil: 'networkidle' })

  await step('Premier lancement : je gère mon entreprise', async () => {
    // Premier choix proposé : il se perdait sous les cartes du cabinet
    assert.match(await main.getByRole('button', { name: /^(Je gère mon entreprise|Créer mon premier dossier)/ }).first().innerText(), /^Je gère mon entreprise/)
    await shot('accueil')
    await main.getByRole('button', { name: /^Je gère mon entreprise/ }).click()
    await dialog.getByLabel('Nom de l’entreprise').fill('Menuiserie Lafarge')
    await dialog.getByLabel('SIREN').fill('552100554')
    await dialog.getByLabel('Adresse', { exact: true }).fill('1 rue de la Paix')
    await dialog.getByLabel('Code postal').fill('75002')
    await dialog.getByLabel('Ville').fill('Paris')
    await dialog.getByRole('button', { name: 'Créer mon entreprise' }).click()
    await main.getByRole('heading', { name: 'Tableau de bord' }).waitFor()
  })
  assert(!process.exitCode, 'sans entreprise, la suite n’a rien à vérifier')

  await step('Le menu se limite aux ventes et aux achats', async () => {
    const labels = await menu.locator('nav button').evaluateAll((all) => all.map((b) => b.getAttribute('aria-label')))
    assert.deepEqual(labels, [
      'Tableau de bord', 'Facture électronique', 'Affaires', 'Clients', 'Agenda et tâches', 'Service après-vente',
      'Devis et factures', 'Catalogue', 'Relances', 'Factures d’achat', 'Mon comptable', 'Mon entreprise',
    ])
    assert.equal(await page.getByRole('button', { name: 'Nouveau dossier' }).count(), 0)
  })

  await step('Logo : choisi, gardé, prêt pour les devis', async () => {
    await open('Mon entreprise')
    await main.getByText('Aucun logo').waitFor()
    const drawn = await page.evaluate(() => {
      const canvas = Object.assign(document.createElement('canvas'), { width: 480, height: 160 })
      const pen = canvas.getContext('2d')
      pen.fillStyle = '#7c2d12'
      pen.fillRect(0, 0, 160, 160)
      pen.font = 'bold 72px sans-serif'
      pen.fillText('Lafarge', 180, 105)
      return canvas.toDataURL('image/png').split(',')[1]
    })
    await main.getByLabel('Choisir un logo').setInputFiles({ name: 'logo.png', mimeType: 'image/png', buffer: Buffer.from(drawn, 'base64') })
    await main.getByText(/^Logo enregistré/).waitFor()
    await page.reload({ waitUntil: 'networkidle' })
    await open('Mon entreprise')
    assert.equal(await main.getByAltText('Logo de Menuiserie Lafarge').evaluate((img) => img.naturalWidth), 480)
    await main.getByRole('button', { name: 'Retirer le logo' }).waitFor()
    await shot('mon-entreprise')
  })

  await step('Catalogue : un article', async () => {
    await open('Catalogue')
    await main.getByRole('button', { name: 'Nouvel article' }).click()
    await dialog.getByLabel('Désignation').fill('Porte en chêne')
    await dialog.getByLabel('Prix unitaire HT').fill('420')
    await dialog.getByRole('button', { name: 'Enregistrer' }).click()
    await main.getByRole('cell', { name: 'Porte en chêne', exact: true }).waitFor()
  })

  await step('Clients : une fiche et son contact', async () => {
    await open('Clients')
    await main.getByRole('button', { name: 'Nouveau client' }).click()
    await dialog.getByLabel('Nom ou raison sociale').fill('Hôtel du Port')
    await dialog.getByLabel('E-mail').fill('compta@hotelduport.fr')
    await dialog.getByLabel('Adresse', { exact: true }).fill('2 rue du Port')
    await dialog.getByLabel('Code postal').fill('69002')
    await dialog.getByLabel('Ville').fill('Lyon')
    await dialog.getByRole('button', { name: 'Enregistrer' }).click()
    await main.getByRole('heading', { name: 'Hôtel du Port' }).waitFor()
    await main.getByRole('button', { name: 'Ajouter un contact' }).click()
    await dialog.getByLabel('Nom', { exact: true }).fill('Anne Roux')
    await dialog.getByLabel('Fonction').fill('Direction')
    await dialog.getByRole('button', { name: 'Enregistrer' }).click()
    await main.getByText('Anne Roux').waitFor()
  })

  let late
  await step('Une facture émise il y a neuf jours reste impayée', async () => {
    const [company] = await fetch(`${base}/api/companies`).then((r) => r.json())
    const api = (path, body) => fetch(`${base}/api/companies/${company.id}${path}`, { method: body ? 'POST' : 'GET', headers: { 'Content-Type': 'application/json' }, body: body && JSON.stringify(body) }).then((r) => r.json())
    const buyer = (await api('/entreprise/clients')).find((c) => c.name === 'Hôtel du Port')
    const past = new Date(Date.now() - 9 * 86400000).toLocaleDateString('sv-SE')
    let fy = company.fiscal_years[0]
    if (past < fy.start_date) { // début janvier : la facture en retard date de l'exercice précédent
      const year = Number(past.slice(0, 4))
      fy = await api('/fiscal-years', { label: `Exercice ${year}`, millesime: year, start_date: `${year}-01-01`, end_date: `${year}-12-31` })
    }
    late = await api('/v3/crm/documents', {
      fiscal_year_id: fy.id, third_party_id: buyer.id, doc_type: 'FACTURE', issue_date: past, due_date: past,
      description: 'Dépannage', lines: [{ description: 'Dépannage', quantity: 1, unit_price: 100, tva_rate: 20 }],
    })
    assert(late.doc_number, `facture refusée : ${late.detail}`)
  })

  let quote
  await step('Affaire : du besoin au devis tiré du catalogue', async () => {
    await open('Affaires')
    await main.getByRole('button', { name: 'Nouvelle affaire' }).click()
    await dialog.getByLabel('Objet de l’affaire').fill('Portes du 1er étage')
    await dialog.getByLabel('Client', { exact: true }).selectOption({ label: 'Hôtel du Port' })
    await dialog.getByLabel('Montant estimé HT').fill('800')
    await dialog.getByRole('button', { name: 'Créer l’affaire' }).click()
    const lead = main.getByRole('region', { name: 'Nouveau contact' })
    await lead.getByText('Portes du 1er étage').waitFor()
    await lead.getByRole('button', { name: 'Ouvrir Portes du 1er étage' }).click()
    await dialog.getByRole('button', { name: 'Nouveau devis' }).click()
    await dialog.getByLabel('Ajouter depuis le catalogue').selectOption({ label: 'Porte en chêne — 420,00 €' })
    await dialog.getByLabel('Quantité, ligne 1').fill('2')
    await dialog.getByRole('button', { name: 'Créer le devis' }).click()
    quote = await dialog.getByText(/^DEV-\d{4}-0001$/).innerText()
    await dialog.getByText('1 008,00 € TTC').waitFor()
    const [file] = await Promise.all([page.waitForEvent('download'), dialog.getByRole('link', { name: 'PDF' }).click()])
    assert.equal(file.suggestedFilename(), `${quote}.pdf`)
    if (process.env.SHOTS) await file.saveAs(join(process.env.SHOTS, 'devis.pdf'))
  })

  await step('Le client accepte : affaire gagnée, puis facture', async () => {
    await dialog.getByRole('button', { name: 'Accepté' }).click()
    await dialog.getByText('Gagnée').first().waitFor()
    await dialog.getByRole('button', { name: 'Facturer' }).click()
    await dialog.getByText('Facturé', { exact: true }).waitFor()
    await shot('affaire')
    await dialog.getByRole('button', { name: 'Fermer' }).click()
    await main.getByRole('region', { name: 'Gagnée' }).getByText('Portes du 1er étage').waitFor()
    await shot('affaires')
    await open('Devis et factures')
    await main.getByRole('row', { name: /FAC-\d{4}-\d{4} Hôtel du Port Portes du 1er étage/ }).waitFor()
    await shot('ventes')
  })

  await step('Affaire perdue : le motif reste visible', async () => {
    await open('Affaires')
    await main.getByRole('button', { name: 'Nouvelle affaire' }).click()
    await dialog.getByLabel('Objet de l’affaire').fill('Bar en zinc')
    await dialog.getByLabel('Client', { exact: true }).selectOption({ label: 'Nouveau contact…' })
    await dialog.getByLabel('Nom ou raison sociale').fill('Café des Arts')
    await dialog.getByRole('button', { name: 'Créer l’affaire' }).click()
    await main.getByRole('button', { name: 'Ouvrir Bar en zinc' }).click()
    await dialog.getByRole('button', { name: 'Nouveau devis' }).click()
    await dialog.getByLabel('Désignation, ligne 1').fill('Bar sur mesure')
    await dialog.getByLabel('Prix unitaire HT, ligne 1').fill('3000')
    await dialog.getByRole('button', { name: 'Créer le devis' }).click()
    await dialog.getByRole('button', { name: 'Refusé' }).click()
    await dialog.getByLabel('Motif du refus').fill('Trop cher')
    await dialog.getByRole('button', { name: 'Confirmer le refus' }).click()
    await dialog.getByText('Motif : Trop cher').waitFor()
    await dialog.getByRole('button', { name: 'Fermer' }).click()
    await main.getByRole('region', { name: 'Perdue' }).getByText('Bar en zinc').waitFor()
  })

  await step('Agenda : une tâche faite', async () => {
    await open('Agenda et tâches')
    await main.getByRole('button', { name: 'Nouvelle tâche' }).click()
    await dialog.getByLabel('À faire').fill('Prendre les cotes')
    await dialog.getByRole('button', { name: 'Enregistrer' }).click()
    await main.getByRole('checkbox', { name: 'Prendre les cotes' }).click()
    await main.getByText('Aucune tâche en attente.').waitFor()
    await shot('agenda')
  })

  await step('Achats : ce qui est à payer, en retard, payé', async () => {
    const day = (shift) => new Date(Date.now() + shift * 86400000).toLocaleDateString('sv-SE')
    const buy = async (supplier, number, ht, due) => {
      await main.getByRole('button', { name: 'Nouvelle facture d’achat' }).click()
      if (await dialog.getByLabel('Fournisseur', { exact: true }).count()) await dialog.getByLabel('Fournisseur', { exact: true }).selectOption({ label: 'Nouveau fournisseur…' })
      await dialog.getByLabel('Nom du fournisseur').fill(supplier)
      await dialog.getByLabel('Numéro de la facture').fill(number)
      await dialog.getByLabel('Date de la facture').fill(day(-1))
      await dialog.getByLabel('À payer avant le').fill(due)
      await dialog.getByLabel('Montant HT').fill(ht)
      await dialog.getByLabel('Nature de la dépense').selectOption({ label: 'Matières premières' })
    }
    await open('Factures d’achat')
    await main.getByText('Aucune facture d’achat.').waitFor()
    await buy('Scierie du Nord', '2025-118', '1000', day(20))
    assert.equal(await dialog.getByLabel('TVA (€)').inputValue(), '200,00')
    await dialog.getByText('1 200,00 € TTC').waitFor()
    await dialog.getByLabel('Facture reçue (PDF ou photo)').setInputFiles({ name: 'scierie.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1.4\n%%EOF') })
    await shot('achat-saisie')
    await dialog.getByRole('button', { name: 'Enregistrer' }).click()
    const wood = main.getByRole('row', { name: /Scierie du Nord/ })
    await wood.getByText('À payer', { exact: true }).waitFor()
    await wood.getByRole('link', { name: 'Voir la facture 2025-118' }).waitFor()

    await buy('Quincaillerie Martin', 'Q-7', '50', day(-1))
    await dialog.getByRole('button', { name: 'Enregistrer' }).click()
    const locks = main.getByRole('row', { name: /Quincaillerie Martin/ })
    await locks.getByText('En retard de 1 jour').waitFor()
    await main.getByRole('button', { name: /^À payer 1 260,00 €/ }).waitFor()
    await main.getByRole('button', { name: /^En retard 60,00 €/ }).waitFor()

    await locks.getByRole('button', { name: 'Noter le paiement' }).click()
    await dialog.getByLabel('Payée par').selectOption({ label: 'Carte bancaire' })
    await dialog.getByRole('button', { name: 'Noter comme payée' }).click()
    await locks.getByText(/^Payée le/).waitFor()
    await main.getByRole('button', { name: /^En retard 0,00 €/ }).waitFor()
    await main.getByRole('button', { name: /^Payées cette année 60,00 €/ }).click()
    await wood.waitFor({ state: 'detached' })
    await locks.getByRole('button', { name: 'Annuler le paiement' }).click()
    await main.getByText('Aucune facture d’achat ne correspond.').waitFor()
    await main.getByRole('button', { name: /^À payer 1 260,00 €/ }).click()
    await locks.getByRole('button', { name: 'Noter le paiement' }).waitFor()
    await shot('achats')
  })

  await step('Achats : la facture ajoutée remplit le formulaire', async () => {
    const day = (shift, locale = 'sv-SE') => new Date(Date.now() + shift * 86400000).toLocaleDateString(locale)
    const sheet = await browser.newPage()
    await sheet.setContent(`<meta charset="utf-8"><p>Électricité Dumont</p><p>SIREN 732 829 320</p><p>Facture N° ED-88</p><p>Date de facture : ${day(-3, 'fr-FR')}</p>
      <p>Date d’échéance : ${day(27, 'fr-FR')}</p><p>Total HT 1250,00 €</p><p>TVA 10 % 125,00 €</p><p>Total TTC 1375,00 €</p>`)
    const pdf = await sheet.pdf()
    await sheet.close()
    const value = (label) => dialog.getByLabel(label, { exact: true }).inputValue()

    await main.getByRole('button', { name: 'Nouvelle facture d’achat' }).click()
    await dialog.getByText(/Ajoutez la facture : ZLCompta remplit le formulaire/).waitFor()
    await dialog.getByLabel('Note').fill('Chantier du port')
    await dialog.getByLabel('Nature de la dépense').selectOption({ label: 'Sous-traitance' })
    await dialog.getByLabel('Facture reçue (PDF ou photo)').setInputFiles({ name: 'dumont.pdf', mimeType: 'application/pdf', buffer: pdf })
    await dialog.getByText(/^Formulaire rempli d’après la facture/).waitFor()
    assert.deepEqual(
      [await value('Nom du fournisseur'), await value('SIREN (facultatif)'), await value('Numéro de la facture'), await value('Date de la facture'), await value('À payer avant le')],
      ['Électricité Dumont', '732829320', 'ED-88', day(-3), day(27)],
    )
    assert.deepEqual([await value('Montant HT'), await value('Taux de TVA'), await value('TVA (€)')], ['1250,00', '10', '125,00'])
    // Ce qui était déjà saisi reste
    assert.deepEqual([await value('Note'), await value('Nature de la dépense')], ['Chantier du port', 'SOUS_TRAITANCE'])
    await shot('achat-lu')
    await dialog.getByRole('button', { name: 'Enregistrer' }).click()
    const row = main.getByRole('row', { name: /Électricité Dumont/ })
    await row.getByRole('link', { name: 'Voir la facture ED-88' }).waitFor()

    // La même facture, ajoutée une seconde fois : fournisseur reconnu, doublon annoncé
    await main.getByRole('button', { name: 'Nouvelle facture d’achat' }).click()
    await dialog.getByLabel('Facture reçue (PDF ou photo)').setInputFiles({ name: 'dumont.pdf', mimeType: 'application/pdf', buffer: pdf })
    await dialog.getByText(/ED-88 de Électricité Dumont est déjà enregistrée/).waitFor()
    assert.equal(await dialog.getByLabel('Fournisseur', { exact: true }).locator('option:checked').innerText(), 'Électricité Dumont')
    await dialog.getByRole('button', { name: 'Annuler' }).click()
    await row.getByRole('button', { name: 'Supprimer la facture ED-88' }).click()
    await row.waitFor({ state: 'detached' })
  })

  await step('Assistant IA : une clé pour lire et écrire', async () => {
    await page.getByRole('button', { name: 'Connecteur IA' }).click()
    const box = page.getByRole('dialog', { name: 'Connecteur IA (MCP)' })
    await box.getByLabel(/^Lire et écrire/).check()
    await box.getByLabel('Nom de la clé').fill('Claude')
    await box.getByRole('button', { name: 'Créer la clé' }).click()
    await box.getByText(/^zlc_pat_/).first().waitFor()
    await box.getByText('Lecture et écriture', { exact: true }).waitFor()
    assert.equal(await box.getByText('Dossiers autorisés').count(), 0)
    await shot('connecteur-ia')
    await box.getByRole('button', { name: 'Fermer' }).click()
    const [key] = await fetch(`${base}/api/mcp/tokens`).then((r) => r.json())
    assert.deepEqual(key.scopes, ['zlcompta:lecture', 'zlcompta:revision', 'zlcompta:saisie'])
    assert.equal(key.company_ids.length, 1)
  })

  await step('Service après-vente : une demande résolue', async () => {
    await open('Service après-vente')
    await main.getByRole('button', { name: 'Nouvelle demande' }).click()
    await dialog.getByLabel('Client', { exact: true }).selectOption({ label: 'Hôtel du Port' })
    await dialog.getByLabel('Problème signalé').fill('Porte qui frotte')
    await dialog.getByRole('button', { name: 'Enregistrer' }).click()
    await main.getByLabel('État de « Porte qui frotte »').selectOption('resolue')
    await main.getByText('Aucune demande en cours.').waitFor()
  })

  await step('Relance : rédigée, jamais envoyée, puis notée', async () => {
    await open('Relances')
    const card = main.getByRole('article', { name: `Facture ${late.doc_number}` })
    await card.getByText('9 jours de retard').waitFor()
    assert.match(await card.getByLabel('Message').inputValue(), new RegExp(late.doc_number))
    await main.getByText(/ZLCompta n’envoie rien/).waitFor()
    await shot('relances')
    await card.getByRole('button', { name: 'Noter comme envoyée' }).click()
    await card.getByText(/^1 relance, la dernière le/).waitFor()
  })

  await step('Fiche client : tout ce qui le concerne', async () => {
    await open('Clients')
    await main.getByLabel('Rechercher un client').fill('hotel')
    await main.getByRole('button', { name: /^Hôtel du Port/ }).click()
    for (const text of ['Portes du 1er étage', quote, 'Porte qui frotte', /^Relance de la facture/]) await main.getByText(text).first().waitFor()
    await shot('client')
  })

  await step('Tableau de bord : les ventes et les meilleurs clients', async () => {
    await open('Tableau de bord')
    await main.getByText('Chiffre d’affaires du mois').waitFor()
    await main.getByText('940,00 €', { exact: true }).first().waitFor()
    await main.getByRole('button', { name: /^À payer TTC 1 260,00 €/ }).waitFor()
    await main.getByRole('button', { name: /^1 facture d’achat à payer en retard/ }).waitFor()
    await shot('tableau-de-bord')
    if (process.env.SHOTS) {
      await page.getByTitle('Passer en mode sombre terminal').click()
      for (const label of ['Affaires', 'Clients', 'Relances', 'Devis et factures', 'Catalogue', 'Factures d’achat', 'Mon comptable', 'Mon entreprise', 'Tableau de bord']) {
        await show(label)
        await shot(`sombre-${label}`)
      }
      await page.getByTitle('Passer en mode clair éditorial').click()
    }
  })

  await step('Mon entreprise : la fiche s’ouvre', async () => {
    await open('Mon entreprise')
    await main.getByLabel('IBAN').fill('FR1420041010050500013M02606')
    await main.getByRole('button', { name: 'Enregistrer' }).click()
    await main.getByText(/^Fiche enregistrée/).waitFor()
    await page.reload({ waitUntil: 'networkidle' })
    await open('Mon entreprise')
    assert.equal(await main.getByLabel('IBAN').inputValue(), 'FR1420041010050500013M02606')
  })

  await step('Nouvelle année : l’exercice suivant s’ouvre d’un clic', async () => {
    const next = new Date().getFullYear() + 1
    await page.clock.setFixedTime(new Date(`${next}-01-05T10:00:00`))
    await page.reload({ waitUntil: 'networkidle' })
    await main.getByText(/^L’exercice s’est terminé le/).waitFor()
    await main.getByRole('button', { name: `Ouvrir l’exercice ${next}` }).click()
    await main.getByText(/^L’exercice s’est terminé le/).waitFor({ state: 'detached' })
    assert.match(await page.getByLabel('Exercice').locator('option:checked').innerText(), new RegExp(next))
    await page.clock.setFixedTime(new Date())
  })

  await step('Petit écran : aucun écran ne déborde', async () => {
    await page.setViewportSize({ width: 375, height: 800 })
    await page.reload({ waitUntil: 'networkidle' })
    assert.equal(await main.getByText(/ancienne version de ZLCompta/).count(), 0, 'alerte de cabinet affichée')
    for (const label of ['Tableau de bord', 'Facture électronique', 'Affaires', 'Clients', 'Agenda et tâches', 'Service après-vente', 'Devis et factures', 'Catalogue', 'Relances', 'Factures d’achat', 'Mon comptable', 'Mon entreprise']) {
      await page.getByRole('button', { name: 'Ouvrir le menu' }).click()
      await show(label)
      const [content, shown] = await page.evaluate(() => [document.documentElement.scrollWidth, window.innerWidth])
      assert(content <= shown + 1, `${label} : largeur ${content} pour ${shown}`)
      await shot(`mobile-${label}`)
    }
    await page.setViewportSize({ width: 1440, height: 900 })
  })

  await step('Retour à la version cabinet, sans rien perdre', async () => {
    await page.reload({ waitUntil: 'networkidle' })
    await menu.getByTitle(/ouvrir le menu du profil/).click()
    await menu.getByRole('button', { name: 'Passer à la version cabinet' }).click()
    await menu.getByRole('button', { name: 'Portefeuille Cabinet' }).click()
    await main.getByText('Menuiserie Lafarge').first().waitFor()
  })

  await step('Plusieurs dossiers : la version entreprise reste visible, et dit pourquoi elle est fermée', async () => {
    const second = await fetch(`${base}/api/companies`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: 'Second dossier', siren: '732829320' }) })
    assert.equal(second.status, 200)
    await page.reload({ waitUntil: 'networkidle' })
    await menu.getByTitle(/ouvrir le menu du profil/).click()
    await menu.getByRole('button', { name: /^Passer à la version entreprise/ }).click()
    assert.match(lastDialog, /une seule entreprise.*2 dossiers actifs/s)
    await menu.getByRole('button', { name: 'Portefeuille Cabinet' }).waitFor()
  })
} finally {
  await browser?.close()
  server.kill()
  await new Promise((r) => (server.exitCode !== null ? r() : server.once('exit', r)))
  rmSync(data, { recursive: true, force: true })
}
console.log(process.exitCode ? 'Version entreprise : des vérifications ont échoué.' : 'Version entreprise : tout est vérifié.')
