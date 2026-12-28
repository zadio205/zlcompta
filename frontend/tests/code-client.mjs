// Accès par code : l'application du cabinet et celle du client, chacune avec son moteur et sa fenêtre.
// Usage : npm run build && node tests/code-client.mjs   (CAPTURES=dossier pour garder les écrans)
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
const PIN = '482915'
const problems = []

function start(port) {
  const data = mkdtempSync(join(tmpdir(), 'zlcompta_code_'))
  const process_ = spawn(python, ['server_entry.py'], {
    cwd: join(root, 'backend'),
    env: { ...process.env, ZLCOMPTA_PORT: port, ZLCOMPTA_DATA_DIR: data, ZLCOMPTA_STATIC_DIR: join(root, 'frontend/dist') },
    stdio: ['ignore', 'ignore', 'inherit'],
  })
  return { base: `http://127.0.0.1:${port}`, data, process: process_ }
}
const cabinet = start('18475')
const client = start('18476')
let browser

try {
  for (const { base } of [cabinet, client])
    for (let i = 0; !(await fetch(`${base}/api/health`).then((r) => r.ok, () => false)); i++) {
      assert(i < 120, `${base} ne répond pas`)
      await new Promise((r) => setTimeout(r, 250))
    }
  assert.equal((await fetch(`${cabinet.base}/api/system/seed-demo`, { method: 'POST' })).status, 200)

  browser = await chromium.launch({ executablePath: process.env.CHROMIUM || undefined })
  const window_ = async ({ base }) => {
    const page = await (await browser.newContext({ viewport: { width: 1280, height: 860 }, locale: 'fr-FR', deviceScaleFactor: 2 })).newPage()
    page.setDefaultTimeout(10000)
    page.on('pageerror', (e) => problems.push(`erreur : ${e.message}`))
    page.on('dialog', (d) => d.accept())
    page.on('request', (r) => /^https?:/.test(r.url()) && !r.url().startsWith(base) && problems.push(`requête extérieure : ${r.url()}`))
    await page.goto(base)
    return page
  }
  const shot = (page, name) => process.env.CAPTURES && page.screenshot({ path: join(process.env.CAPTURES, `${name}.png`) })
  const step = (name) => console.log(`  ✓ ${name}`)

  const desk = await window_(cabinet)
  await desk.getByRole('button', { name: 'Espace Client & Pièces' }).first().click()
  await desk.getByRole('button', { name: "Donner un code d'accès" }).click()
  const codes = desk.getByRole('dialog', { name: 'Accès des clients par code' })
  await codes.getByText('Adresse inscrite dans les codes').click()
  await codes.getByLabel('Adresse du cabinet').fill('127.0.0.1')
  await codes.getByRole('button', { name: "Activer l'accès des clients" }).click()
  await codes.getByText('Accès ouvert').waitFor()
  await codes.getByLabel('Nom et prénom du client').fill('Sophie Laurent')
  await codes.getByLabel('Balance générale').check()
  await codes.getByLabel(/^Grand livre/).check()
  await codes.getByRole('button', { name: 'Créer son code' }).click()
  const code = await codes.getByTestId('code-acces').innerText()
  const activation = await codes.getByTestId('code-activation').innerText()
  assert.match(code, /^ZLC-/)
  await shot(desk, '1-cabinet-donne-un-code')
  await codes.getByRole('button', { name: 'Fermer', exact: true }).click()
  await desk.getByText('Accès client : Sophie Laurent.').waitFor()
  step('le cabinet ouvre l’accès et crée un code')

  const mine = await window_(client)
  await mine.getByRole('button', { name: "J'ai un code d'accès" }).first().click()
  await mine.getByLabel("Code d'accès", { exact: true }).last().fill(code.slice(0, -6))
  await mine.getByRole('button', { name: 'Ouvrir mon dossier' }).click()
  await mine.getByRole('alert').getByText('mal copié').waitFor()
  await mine.getByLabel("Code d'accès", { exact: true }).last().fill(code)
  await shot(mine, '2-client-colle-son-code')
  await mine.getByRole('button', { name: 'Ouvrir mon dossier' }).click()
  await mine.getByText('Bienvenue Sophie Laurent').waitFor()
  await mine.getByLabel('Choisissez votre code personnel').fill(PIN)
  await mine.getByLabel('Répétez ce code').fill(PIN)
  await shot(mine, '3-client-choisit-son-code-personnel')
  await mine.getByRole('button', { name: 'Continuer' }).click()
  await mine.getByLabel("Code d'activation").fill(activation)
  await mine.getByRole('button', { name: 'Activer cet appareil' }).click()
  await mine.getByRole('heading', { name: 'Espace client' }).waitFor()
  await mine.getByText('Rien à envoyer pour le moment.').waitFor()
  step('le client entre avec son code')

  await mine.getByLabel('Choisir ou photographier').setInputFiles({ name: 'facture-eau.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1.4\n%%EOF') })
  await mine.getByText('facture-eau.pdf').first().waitFor()
  await shot(mine, '4-client-dans-son-dossier')

  // Elle lit la balance et le grand livre, et rien de plus
  await mine.getByRole('button', { name: 'Balance générale' }).click()
  await mine.getByRole('region', { name: 'Balance générale' }).getByText('Total', { exact: true }).waitFor()
  assert.equal(await mine.getByRole('button', { name: 'Bilan', exact: true }).count(), 0)
  await mine.getByRole('heading', { name: 'Consulter ma comptabilité' }).evaluate((e) => e.scrollIntoView())
  await shot(mine, '6-client-consulte-la-balance')
  const [pdf] = await Promise.all([mine.waitForEvent('download'), mine.getByRole('button', { name: 'Télécharger en PDF' }).click()])
  assert.match(pdf.suggestedFilename(), /^balance-\d{4}\.pdf$/)
  await mine.getByRole('button', { name: 'Grand livre' }).click()
  const account = mine.locator('details').first()
  await account.locator('summary').click()
  await account.getByRole('table').waitFor()
  await mine.getByRole('heading', { name: 'Consulter ma comptabilité' }).evaluate((e) => e.scrollIntoView())
  await shot(mine, '7-client-consulte-le-grand-livre')
  await mine.getByLabel('Chercher dans le grand livre').fill('zzzzzz')
  await mine.getByRole('button', { name: 'Chercher', exact: true }).click()
  await mine.getByText('Aucune ligne trouvée.').waitFor()
  step('le client consulte les états choisis par le cabinet')

  await desk.reload()
  await desk.getByRole('button', { name: 'Espace Client & Pièces' }).first().click()
  await desk.getByText('facture-eau.pdf').first().waitFor()
  step('sa pièce arrive au cabinet')

  await mine.getByRole('button', { name: 'Revenir à mes dossiers' }).click()
  await mine.getByText('Bienvenue dans ZLCompta').waitFor()
  await mine.getByRole('button', { name: "J'ai un code d'accès" }).first().click()
  await mine.getByRole('button', { name: 'Ouvrir mon espace' }).click()
  await mine.getByRole('heading', { name: 'Espace client' }).waitFor()
  await mine.getByRole('button', { name: 'Quitter' }).click()
  await mine.getByLabel('Code personnel').fill(PIN)
  await mine.getByRole('button', { name: 'Ouvrir', exact: true }).click()
  await mine.getByRole('heading', { name: 'Espace client' }).waitFor()
  step('il passe de ses dossiers au cabinet, et revient avec son code personnel')

  await desk.getByRole('button', { name: "Donner un code d'accès" }).click()
  await codes.getByText('Peut consulter : balance générale, grand livre').waitFor()
  await codes.getByRole('button', { name: 'Modifier' }).click()
  await codes.getByLabel('Balance générale').first().uncheck()
  await codes.getByLabel('Bilan').first().check()
  await shot(desk, '8-cabinet-change-les-etats')
  await codes.getByRole('button', { name: 'Enregistrer les accès' }).click()
  await codes.getByText('Peut consulter : bilan, grand livre').waitFor()
  await mine.reload()
  await mine.getByRole('button', { name: 'Bilan', exact: true }).click()
  await mine.getByRole('region', { name: 'Passif' }).getByText('Total général').waitFor()
  assert.equal(await mine.getByRole('button', { name: 'Balance générale' }).count(), 0)
  step('le cabinet change les états : le client le voit aussitôt')
  await codes.getByRole('button', { name: "Fermer l'accès" }).click()
  await codes.getByText('Accès fermé').waitFor()
  await mine.reload()
  await mine.getByText('Cabinet injoignable').waitFor()
  await shot(mine, '5-cabinet-injoignable')
  await mine.getByRole('button', { name: "J'ai un nouveau code d'accès" }).click()
  await mine.getByRole('dialog', { name: "Code d'accès" }).getByRole('button', { name: 'Fermer' }).click()
  await codes.getByRole('button', { name: "Activer l'accès des clients" }).click()
  await codes.getByText('Accès ouvert').waitFor()
  await mine.getByRole('button', { name: 'Réessayer' }).click()
  await mine.getByRole('heading', { name: 'Espace client' }).waitFor()
  step('cabinet fermé puis rouvert : le client est prévenu, puis retrouve son dossier')

  await codes.getByRole('button', { name: "Retirer l'accès" }).click()
  await codes.getByText('Dernière venue').waitFor({ state: 'detached' })
  await mine.reload()
  await mine.getByText("n'est pas reconnu par votre cabinet").waitFor()
  step('accès retiré : le client ne voit plus rien')

  assert.deepEqual(problems, [])
} catch (e) {
  process.exitCode = 1
  console.error(`  ✗ ${e.stack}`, problems)
} finally {
  await browser?.close()
  for (const { process: p, data } of [cabinet, client]) {
    const ended = new Promise((r) => p.once('exit', r))
    p.kill()
    await ended
    rmSync(data, { recursive: true, force: true })
  }
}
