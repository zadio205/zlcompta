// Envoi automatique au comptable : l'application du cabinet et celle de l'entreprise, chacune avec son moteur et sa fenêtre.
// Usage : npm run build && node tests/comptable.mjs   (SHOTS=dossier pour garder les écrans)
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
const door = { address: '127.0.0.1', port: 18451 } // pas celui de code-client.mjs : les deux tests peuvent tourner ensemble
const problems = []

function start(port) {
  const data = mkdtempSync(join(tmpdir(), 'zlcompta_envoi_'))
  const process_ = spawn(python, ['server_entry.py'], {
    cwd: join(root, 'backend'),
    env: { ...process.env, ZLCOMPTA_PORT: port, ZLCOMPTA_DATA_DIR: data, ZLCOMPTA_ENVOI_SECONDES: '1', ZLCOMPTA_STATIC_DIR: join(root, 'frontend/dist') },
    stdio: ['ignore', 'ignore', 'inherit'],
  })
  return { base: `http://127.0.0.1:${port}`, data, process: process_ }
}
const cabinet = start('18477')
const shop = start('18478')
let browser

const call = async ({ base }, method, path, body) => {
  const file = body instanceof FormData
  const res = await fetch(base + path, { method, body: file ? body : body && JSON.stringify(body), headers: file ? {} : { 'Content-Type': 'application/json' } })
  assert(res.ok, `${method} ${path} : ${res.status} ${res.ok ? '' : await res.text()}`)
  return res.json()
}
const address = { address: '1 rue de la Paix', postal_code: '75002', city: 'Paris' }

try {
  for (const { base } of [cabinet, shop])
    for (let i = 0; !(await fetch(`${base}/api/health`).then((r) => r.ok, () => false)); i++) {
      assert(i < 120, `${base} ne répond pas`)
      await new Promise((r) => setTimeout(r, 250))
    }
  const company = { name: 'Menuiserie Lafarge', siren: '552100554', initial_millesime: Number(today.slice(0, 4)), ...address }
  const file = await call(cabinet, 'POST', '/api/companies', company)
  const mine = await call(shop, 'POST', '/api/companies', company)
  await call(shop, 'PUT', '/api/usage', { usage: 'ENTREPRISE' })
  const buy = async (number, withFile) => {
    const purchase = await call(shop, 'POST', `/api/companies/${mine.id}/entreprise/achats`, { supplier: { name: 'Scierie du Nord' }, number, issue_date: today, amount_ht: 1000, tva_rate: 20, nature: 'MATIERES' })
    if (!withFile) return
    const body = new FormData()
    body.append('file', new Blob([`%PDF-1.4\n% ${number}\n%%EOF`], { type: 'application/pdf' }), 'facture.pdf')
    await call(shop, 'PUT', `/api/companies/${mine.id}/entreprise/achats/${purchase.id}/piece`, body)
  }
  await buy('SN-1', true)
  await buy('SN-2', false)

  await call(cabinet, 'PUT', '/api/acces-clients', { enabled: false, port: door.port })
  browser = await chromium.launch({ executablePath: process.env.CHROMIUM || undefined })
  const window_ = async ({ base }) => {
    const page = await (await browser.newContext({ viewport: { width: 1360, height: 900 }, locale: 'fr-FR' })).newPage()
    page.setDefaultTimeout(12000)
    page.on('pageerror', (e) => problems.push(`erreur : ${e.message}`))
    page.on('dialog', (d) => d.accept())
    page.on('request', (r) => /^https?:/.test(r.url()) && !r.url().startsWith(base) && problems.push(`requête extérieure : ${r.url()}`))
    await page.goto(base)
    return page
  }
  const shot = (page, name) => process.env.SHOTS && page.screenshot({ path: join(process.env.SHOTS, `${name}.png`), fullPage: true })
  const step = (name) => console.log(`  ✓ ${name}`)

  const desk = await window_(cabinet)
  await desk.getByRole('button', { name: 'Espace Client & Pièces' }).first().click()
  await desk.getByRole('button', { name: "Donner un code d'accès" }).click()
  const codes = desk.getByRole('dialog', { name: 'Accès des clients par code' })
  await codes.getByText('Adresse inscrite dans les codes').click()
  await codes.getByLabel('Adresse du cabinet').fill('127.0.0.1')
  await codes.getByRole('button', { name: "Activer l'accès des clients" }).click()
  await codes.getByText('Accès ouvert').waitFor()
  await codes.getByLabel('Nom et prénom du client').fill('Menuiserie Lafarge')
  await codes.getByRole('button', { name: 'Créer son code' }).click()
  const code = await codes.getByTestId('code-acces').innerText()
  const activation = await codes.getByTestId('code-activation').innerText()
  await codes.getByRole('button', { name: 'Fermer', exact: true }).click()
  step('le cabinet donne un code à l’entreprise')

  const page = await window_(shop)
  const main = page.locator('main')
  await page.locator('aside').getByRole('button', { name: 'Mon comptable', exact: true }).click()
  await main.getByLabel('Code d’accès').fill(code.slice(0, -6))
  await main.getByRole('button', { name: 'Vérifier le code' }).click()
  await main.getByRole('alert').getByText('mal copié').waitFor()
  await shot(page, 'comptable-1-code')
  await main.getByLabel('Code d’accès').fill(code)
  await main.getByRole('button', { name: 'Vérifier le code' }).click()
  await main.getByText('Code reconnu').waitFor()
  await main.getByLabel('Code d’activation').fill(activation)
  await shot(page, 'comptable-2-activation')
  await main.getByRole('button', { name: 'Relier mon entreprise' }).click()
  await main.getByRole('heading', { name: 'Envoi automatique arrêté' }).waitFor()
  await main.getByText('Dossier « Menuiserie Lafarge » chez votre cabinet.').waitFor()
  await main.getByRole('heading', { name: '1 facture à envoyer' }).waitFor()
  await main.getByText('1 facture d’achat sans document').waitFor()
  await shot(page, 'comptable-3-relie')
  step('l’entreprise se relie, et voit ce qui partira')

  await main.getByLabel('Factures d’achat').uncheck()
  await main.getByRole('heading', { name: 'Rien à envoyer' }).waitFor()
  await main.getByLabel('Factures d’achat').check()
  await main.getByRole('heading', { name: '1 facture à envoyer' }).waitFor()
  assert.equal((await call(cabinet, 'GET', `/api/companies/${file.id}/client-space`)).deposits.length, 0)
  step('rien ne part avant son accord')

  await main.getByRole('button', { name: 'Activer l’envoi automatique' }).click()
  await main.getByRole('heading', { name: 'Envoi automatique activé' }).waitFor()
  await main.getByRole('row', { name: /SN-1/ }).getByText('Reçue par le cabinet').waitFor()
  await buy('SN-3', true)
  await main.getByRole('row', { name: /SN-3/ }).getByText('Reçue par le cabinet').waitFor()
  step('les factures partent seules, les nouvelles aussi')

  await desk.reload()
  await desk.getByRole('button', { name: 'Espace Client & Pièces' }).first().click()
  await desk.getByText(/Scierie du Nord SN-3\.pdf/).first().waitFor()
  await shot(desk, 'comptable-4-cabinet')
  step('elles arrivent dans l’espace client du cabinet')

  const { deposits } = await call(cabinet, 'GET', `/api/companies/${file.id}/client-space`)
  const at = (n) => `/api/companies/${file.id}/client-space/deposits/${deposits.find((d) => d.comment.includes(n)).id}`
  await call(cabinet, 'POST', `${at('SN-1')}/accept`)
  await call(cabinet, 'POST', `${at('SN-3')}/refuse`, { reason: 'Page 2 illisible' })
  await main.getByRole('button', { name: 'Envoyer maintenant' }).click()
  await main.getByRole('row', { name: /SN-1/ }).getByText('Acceptée').waitFor()
  const refused = main.getByRole('row', { name: /SN-3/ })
  await refused.getByText('Page 2 illisible').waitFor()
  await shot(page, 'comptable-5-reponses')
  await page.locator('aside').getByRole('button', { name: 'Tableau de bord', exact: true }).click()
  await main.getByRole('button', { name: '1 facture à revoir pour votre comptable' }).click()
  await refused.getByRole('button', { name: 'Renvoyer' }).click()
  await refused.getByText('Reçue par le cabinet').waitFor()
  step('la réponse du cabinet revient, un refus se renvoie')

  await call(cabinet, 'PUT', '/api/acces-clients', { enabled: false, ...door })
  await buy('SN-4', true)
  await main.getByRole('alert').getByText('ne répond pas').waitFor()
  await main.getByRole('heading', { name: '1 facture à envoyer' }).waitFor()
  await shot(page, 'comptable-6-cabinet-ferme')
  await call(cabinet, 'PUT', '/api/acces-clients', { enabled: true, ...door })
  await main.getByRole('row', { name: /SN-4/ }).getByText('Reçue par le cabinet').waitFor({ timeout: 25000 })
  step('cabinet éteint : la facture attend, puis part')

  await main.getByRole('button', { name: 'Suspendre' }).click()
  await main.getByRole('heading', { name: 'Envoi automatique arrêté' }).waitFor()
  await main.getByRole('button', { name: 'Se déconnecter' }).click()
  await main.getByRole('heading', { name: 'Relier mon entreprise à mon cabinet' }).waitFor()
  step('elle suspend, puis se déconnecte')

  await page.setViewportSize({ width: 390, height: 844 })
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth), false)
  assert.deepEqual(problems, [])
  console.log('Envoi au comptable : tout est vérifié.')
} catch (e) {
  process.exitCode = 1
  console.error(`  ✗ ${e.stack}`, problems)
} finally {
  await browser?.close()
  for (const { process: p, data } of [cabinet, shop]) {
    const ended = new Promise((r) => p.once('exit', r))
    p.kill()
    await ended
    rmSync(data, { recursive: true, force: true })
  }
}
