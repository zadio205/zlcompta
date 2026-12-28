// Liaison ACD dans la vraie interface, reliée à un faux serveur ACD : connexion, dossier, codes, envoi puis réception.
// Usage : npm run build && node tests/liaison-acd.mjs   (Playwright local, ou indiqué par NODE_PATH)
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
const port = process.env.PORT || '18474'
const base = `http://127.0.0.1:${port}`
const data = mkdtempSync(join(tmpdir(), 'zlcompta_acd_'))

const server = spawn(python, ['tests/serve_with_fake_acd.py'], {
  cwd: join(root, 'backend'),
  env: { ...process.env, ZLCOMPTA_PORT: port, ZLCOMPTA_DATA_DIR: data, ZLCOMPTA_STATIC_DIR: process.env.DIST || join(root, 'frontend/dist') },
  stdio: ['ignore', 'ignore', 'inherit'],
})
let browser
try {
  for (let i = 0; ; i++) {
    if (await fetch(`${base}/api/health`).then((r) => r.ok, () => false)) break
    assert(i < 120, 'le serveur ne répond pas')
    await new Promise((r) => setTimeout(r, 250))
  }
  assert.equal((await fetch(`${base}/api/system/seed-demo`, { method: 'POST' })).status, 200)
  browser = await chromium.launch({ executablePath: process.env.CHROMIUM || undefined })
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, locale: 'fr-FR', deviceScaleFactor: process.env.CAPTURES ? 2 : 1 })
  page.setDefaultTimeout(10000)
  const problems = []
  page.on('pageerror', (e) => problems.push(e.message))
  page.on('response', (r) => r.status() >= 500 && problems.push(`${r.status()} ${r.url()}`))
  page.on('dialog', (d) => d.accept())
  const main = page.locator('main')
  const capture = async (name) => process.env.CAPTURES && page.screenshot({ path: join(process.env.CAPTURES, `${name}.png`) })
  const step = async (name, action) => {
    await action()
    assert.deepEqual(problems, [])
    console.log(`  ✓ ${name}`)
  }

  await page.goto(base, { waitUntil: 'networkidle' })
  const year = page.getByLabel('Exercice', { exact: true })
  await year.selectOption(await year.locator('option', { hasText: '2025' }).first().getAttribute('value'))
  await page.getByRole('button', { name: 'Liaison ACD', exact: true }).click()

  await step('Un mauvais mot de passe est expliqué, le bon connecte', async () => {
    await main.getByLabel('Adresse du serveur ACD').fill('https://acd.moncabinet.example/cnx')
    await main.getByLabel('Identifiant ACD').fill('API')
    await main.getByLabel('Mot de passe ACD').fill('faux')
    await main.getByRole('button', { name: 'Se connecter à ACD' }).click()
    await main.getByRole('alert').getByText(/refuse ces identifiants/).waitFor()
    await main.getByLabel('Mot de passe ACD').fill('secret-acd')
    await capture('1-connexion')
    await main.getByRole('button', { name: 'Se connecter à ACD' }).click()
    await main.getByText('ZLCompta est connecté à ACD.').waitFor()
  })

  await step('Le dossier au même SIREN est proposé, un autre demande confirmation', async () => {
    await main.getByRole('button', { name: 'Afficher les dossiers ACD' }).click()
    const choice = main.getByLabel('Dossier ACD', { exact: true })
    const link = main.getByRole('button', { name: 'Relier ce dossier' })
    await main.getByText(/Même SIREN des deux côtés/).waitFor()
    await choice.selectOption('AUTRE')
    assert(await link.isDisabled(), 'un SIREN différent doit être confirmé')
    await choice.selectOption('DEMO')
    await link.click()
    await main.getByRole('button', { name: "Comparer l'exercice 2025" }).click()
    await main.getByRole('tab', { name: /^Vers ACD/ }).waitFor()
  })

  const count = async (name) => Number((await main.getByRole('tab', { name }).innerText()).match(/\((\d+)\)/)[1])

  await step('Un tiers inconnu d’ACD y est créé, un compte est choisi', async () => {
    const missing = main.getByRole('region', { name: 'Codes ACD à indiquer' })
    await capture('2-codes')
    const before = await count(/^Vers ACD/)
    const supplier = missing.getByRole('listitem').filter({ hasText: 'Transport Express' })
    await supplier.getByRole('button', { name: 'Créer dans ACD' }).click()
    await supplier.getByRole('button', { name: 'Créer ce tiers dans ACD' }).click()
    await supplier.waitFor({ state: 'detached' })
    assert(await count(/^Vers ACD/) > before)
    const account = missing.getByRole('listitem').filter({ hasText: /^Compte / }).first()
    const text = await account.innerText()
    await account.getByRole('textbox').or(account.getByRole('combobox')).fill('62600000')
    await missing.getByRole('button', { name: /^Enregistrer 1 code/ }).click()
    await missing.getByText(text.split('\n')[0]).waitFor({ state: 'detached' })
  })

  await step('Les écritures cochées partent, par paquets, une seule fois', async () => {
    const ready = await count(/^Vers ACD/)
    assert(ready > 0)
    await main.getByRole('button', { name: /^Cocher tout/ }).click()
    await capture('3-envoi')
    await main.getByRole('button', { name: `Envoyer ${ready} écritures vers ACD` }).click()
    await main.getByText(`${ready} écritures dans ACD.`).waitFor()
    assert.equal(await count(/^Vers ACD/), 0)
    assert.equal(await count(/^Depuis ACD/), 2, 'les écritures envoyées ne doivent pas revenir')
  })

  await step('Les écritures saisies dans ACD arrivent en brouillard', async () => {
    await main.getByRole('tab', { name: /^Depuis ACD/ }).click()
    await main.getByRole('button', { name: /^Cocher tout/ }).click()
    await capture('4-reception')
    await main.getByRole('button', { name: 'Recevoir 2 écritures' }).click()
    await main.getByText(/2 écritures en brouillard dans ZLCompta/).waitFor()
    await main.getByText(/Aucune écriture à recevoir/).waitFor()
    await page.getByRole('button', { name: 'Saisie & Journaux', exact: true }).click()
    await main.getByText('OVHcloud décembre').first().waitFor()
  })
} catch (e) {
  process.exitCode = 1
  console.error(e)
} finally {
  await browser?.close()
  server.kill()
  await new Promise((r) => server.once('exit', r))
  rmSync(data, { recursive: true, force: true })
}
