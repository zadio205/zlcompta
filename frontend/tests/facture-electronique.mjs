// Facture électronique d'une TPE/PME, du premier branchement au paiement, face à une fausse plateforme Super PDP sur ce poste.
// Usage : npm run build && node tests/facture-electronique.mjs   (SHOTS=dossier pour garder les écrans)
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
const today = new Date().toLocaleDateString('sv-SE') // AAAA-MM-JJ
const later = new Date(Date.now() + 30 * 864e5).toLocaleDateString('sv-SE')
const problems = []
const [SHOP, PDP] = ['http://127.0.0.1:18479', 'http://127.0.0.1:18460']
const data = mkdtempSync(join(tmpdir(), 'zlcompta_pdp_'))
const run = (args, env = {}) => spawn(python, args, { cwd: join(root, 'backend'), env: { ...process.env, ZLCOMPTA_DATA_DIR: data, ...env }, stdio: ['ignore', 'ignore', 'inherit'] })
const programs = [
  run(['tests/superpdp_fake.py', '18460'], { ZLCOMPTA_DATA_DIR: join(data, 'plateforme') }),
  run(['server_entry.py'], { ZLCOMPTA_PORT: '18479', ZLCOMPTA_SUPERPDP_URL: PDP, ZLCOMPTA_SUPERPDP_SECONDES: '1', ZLCOMPTA_STATIC_DIR: join(root, 'frontend/dist') }),
]
let browser

const call = async (method, url, body) => {
  const res = await fetch(url, { method, body: body && JSON.stringify(body), headers: { 'Content-Type': 'application/json' } })
  assert(res.ok, `${method} ${url} : ${res.status} ${res.ok ? '' : await res.text()}`)
  return res.json()
}
const pdp = (path, body = {}) => call('POST', `${PDP}/_test/${path}`, body)
const address = { address: '1 rue de la Paix', postal_code: '75002', city: 'Paris' }

try {
  for (const url of [`${SHOP}/api/health`, `${PDP}/_test/etat`])
    for (let i = 0; !(await fetch(url).then((r) => r.ok, () => false)); i++) {
      assert(i < 120, `${url} ne répond pas`)
      await new Promise((r) => setTimeout(r, 250))
    }
  const mine = await call('POST', `${SHOP}/api/companies`, { name: 'Menuiserie Lafarge', siren: '552100554', initial_millesime: Number(today.slice(0, 4)), ...address })
  await call('PUT', `${SHOP}/api/usage`, { usage: 'ENTREPRISE' })
  const base = `${SHOP}/api/companies/${mine.id}`
  const year = mine.fiscal_years.find((y) => y.millesime === Number(today.slice(0, 4)))
  const hotel = await call('POST', `${base}/entreprise/clients`, { name: 'Hôtel du Port', siren: '433455482', ...address })
  const camille = await call('POST', `${base}/entreprise/clients`, { name: 'Camille Martin', siren: '', ...address })
  const sell = (client, amount) =>
    call('POST', `${base}/v3/crm/documents`, {
      fiscal_year_id: year.id, third_party_id: client.id, doc_type: 'FACTURE', issue_date: today, due_date: later, description: 'Pose de portes',
      lines: [{ description: 'Pose de portes', quantity: 1, unit_price: amount, tva_rate: 20, account_num: '706000' }],
    })
  const first = await sell(hotel, 500)
  const second = await sell(camille, 80)
  const account = await pdp('compte', { siren: '552100554' })
  await pdp('annuaire', { address: '433455482' })

  browser = await chromium.launch({ executablePath: process.env.CHROMIUM || undefined })
  const page = await (await browser.newContext({ viewport: { width: 1360, height: 900 }, locale: 'fr-FR' })).newPage()
  page.setDefaultTimeout(12000)
  page.on('pageerror', (e) => problems.push(`erreur : ${e.message}`))
  const asked = []
  page.on('dialog', (d) => { asked.push(d.message()); d.accept() })
  page.on('request', (r) => /^https?:/.test(r.url()) && !r.url().startsWith(SHOP) && problems.push(`requête extérieure : ${r.url()}`))
  await page.goto(SHOP)
  const shot = (name) => process.env.SHOTS && page.screenshot({ path: join(process.env.SHOTS, `${name}.png`), fullPage: true })
  const step = (name) => console.log(`  ✓ ${name}`)
  const main = page.locator('main')
  const open = (name) => page.locator('aside').getByRole('button', { name, exact: true }).click()
  const section = (title) => main.locator('section').filter({ has: page.getByRole('heading', { name: title }) })

  await open('Facture électronique')
  await main.getByLabel('Identifiant de l’application (client_id)').fill(account.client_id)
  await main.getByLabel('Code secret (client_secret)').fill('faux')
  await main.getByRole('button', { name: 'Relier mon compte' }).click()
  await main.getByRole('alert').getByText('ne reconnaît pas ces identifiants').waitFor()
  await shot('pdp-1-connexion')
  await main.getByLabel('Code secret (client_secret)').fill(account.client_secret)
  await main.getByRole('button', { name: 'Relier mon compte' }).click()
  await main.getByRole('heading', { name: 'Compte relié : Menuiserie Lafarge' }).waitFor()
  await main.getByRole('heading', { name: '2 factures à envoyer' }).waitFor()
  assert.deepEqual((await pdp('etat')).envoyees, [])
  await shot('pdp-2-relie')
  step('l’entreprise relie son compte, rien ne part encore')

  await main.getByText('cochez « Particulier »').waitFor()
  await main.getByRole('button', { name: 'Ouvrir la fiche de Camille Martin' }).click()
  const card = page.getByRole('dialog', { name: 'Modifier Camille Martin' })
  await card.getByLabel('Particulier').check()
  assert.equal(await card.getByLabel('SIREN', { exact: true }).count(), 0)
  await card.getByLabel('E-mail').fill('camille@exemple.fr')
  await shot('pdp-3-particulier')
  await card.getByRole('button', { name: 'Enregistrer' }).click()
  await main.getByRole('button', { name: 'Envoyer les 2 factures prêtes' }).click()
  await section('Factures envoyées').getByRole('row', { name: /Hôtel du Port/ }).getByText('Déposée').waitFor()
  await section('Factures envoyées').getByRole('row', { name: /Camille Martin/ }).getByText('Déposée').waitFor()
  assert.match(asked.at(-1), /Un envoi ne s’annule pas/)
  assert.deepEqual((await pdp('etat')).envoyees.sort(), [first.doc_number, second.doc_number].sort())
  step('ce qui manque est expliqué, puis les deux factures partent')

  for (const code of ['fr:200', 'fr:202']) await pdp('statut', { number: first.doc_number, code })
  await pdp('statut', { number: first.doc_number, code: 'fr:205' })
  await section('Factures envoyées').getByRole('row', { name: /Hôtel du Port/ }).getByText('Approuvée').waitFor({ timeout: 20000 })
  await call('PATCH', `${base}/v3/crm/documents/${first.id}/pay`)
  await section('Factures envoyées').getByRole('row', { name: /Hôtel du Port/ }).getByText('Encaissée').waitFor({ timeout: 20000 })
  await pdp('statut', { number: second.doc_number, code: 'fr:213', reason: 'CALCUL_ERR', note: 'Total faux' })
  await section('Factures envoyées').getByText('Erreur de calcul : Total faux').waitFor({ timeout: 20000 })
  await shot('pdp-4-statuts')
  step('les réponses reviennent seules, un paiement noté est déclaré')

  for (const number of ['SN-1', 'SN-2', 'SN-3']) await pdp('livraison', { company: account.company, number, buyer: '552100554' })
  await open('Tableau de bord')
  await main.getByRole('button', { name: '1 facture de vente refusée ou non envoyée' }).waitFor()
  for (let i = 0; !(await main.getByRole('button', { name: '3 factures reçues à traiter' }).count()); i++) {
    assert(i < 30, 'le tableau de bord ne signale pas les factures reçues')
    await page.waitForTimeout(500)
    await open('Clients')
    await open('Tableau de bord')
    await page.waitForTimeout(300)
  }
  await main.getByRole('button', { name: '3 factures reçues à traiter' }).click()
  const row = (n) => section('Factures reçues').getByRole('row', { name: new RegExp(n) })
  await row('SN-1').getByRole('button', { name: 'Enregistrer dans mes achats' }).click()
  const form = page.getByRole('dialog', { name: 'Nouvelle facture d’achat' })
  await form.getByText('Formulaire rempli d’après la facture').waitFor()
  assert.equal(await form.getByLabel('Numéro de la facture').inputValue(), 'SN-1')
  assert.equal(await form.getByLabel('Montant HT').inputValue(), '1000,00')
  await form.getByLabel('Nature de la dépense').selectOption({ index: 1 })
  await shot('pdp-5-achat')
  await form.getByRole('button', { name: 'Enregistrer' }).click()
  await row('SN-1').getByText('Dans vos achats').waitFor()
  await row('SN-1').getByText('Prise en charge').waitFor({ timeout: 20000 })
  step('une facture reçue devient un achat, déjà rempli')

  await row('SN-2').getByRole('button', { name: 'Contester ou refuser la facture SN-2' }).click()
  const answer = page.getByRole('dialog', { name: 'Répondre à la facture SN-2' })
  await answer.getByLabel('Motif').selectOption('Prix différent de celui convenu')
  await answer.getByLabel('Refuser définitivement').check()
  assert.equal(await answer.getByLabel('Motif').locator('option', { hasText: 'Prix' }).count(), 0)
  await answer.getByLabel('Motif').selectOption('Facture reçue en double')
  await answer.getByLabel('Explication pour le fournisseur').fill('Déjà reçue')
  await shot('pdp-6-refus')
  await answer.getByRole('button', { name: 'Refuser la facture' }).click()
  await row('SN-2').getByText('Refusée', { exact: true }).waitFor()
  await row('SN-3').getByRole('button', { name: 'Classer la facture SN-3' }).click()
  await row('SN-3').getByText('Classée').waitFor()
  assert((await pdp('etat')).statuts.includes('fr:210'))
  await shot('pdp-7-recues')
  step('elle se refuse avec un motif admis, ou se classe')

  await main.getByLabel('Envoyer mes nouvelles factures sans me demander').click()
  await main.getByText('Envoi automatique activé.').waitFor()
  const third = await sell(hotel, 900)
  await section('Factures envoyées').getByRole('row', { name: new RegExp(third.doc_number) }).waitFor({ timeout: 20000 })
  step('avec son accord, les suivantes partent seules')

  await page.setViewportSize({ width: 390, height: 844 })
  await shot('pdp-8-telephone')
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth), false)
  await page.setViewportSize({ width: 1360, height: 900 })
  await main.getByRole('button', { name: 'Retirer ce compte' }).click()
  await main.getByRole('heading', { name: 'Relier mon compte Super PDP' }).waitFor()
  step('elle retire son compte')

  assert.deepEqual(problems, [])
  console.log('Facture électronique : tout est vérifié.')
} catch (e) {
  process.exitCode = 1
  console.error(`  ✗ ${e.stack}`, problems)
} finally {
  await browser?.close()
  for (const p of programs) {
    const ended = p.exitCode === null ? new Promise((r) => p.once('exit', r)) : null
    p.kill()
    await ended
  }
  rmSync(data, { recursive: true, force: true })
}
