// Portail web dans un vrai navigateur : du lien du propriétaire jusqu'au client, sans page de connexion.
// Usage : npm run build && node tests/portail.mjs   (CAPTURES=dossier pour garder les écrans)
import assert from 'node:assert/strict'
import { execFileSync, spawn } from 'node:child_process'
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
const base = `http://localhost:${port}`
const data = mkdtempSync(join(tmpdir(), 'zlcompta_portail_'))
const env = { ...process.env, ZLCOMPTA_DATA_DIR: data, ZLCOMPTA_SITE: base, ZLCOMPTA_STATIC_DIR: join(root, 'frontend/dist') }
const cwd = join(root, 'backend')

const ownerUrl = execFileSync(python, ['server_entry.py', 'portail', 'lien-proprietaire', 'Zoé Propriétaire'], { cwd, env })
  .toString()
  .match(/http\S+#invitation=\S+/)[0]
const portal = spawn(python, ['server_entry.py', 'portail', '--host', '127.0.0.1', '--port', port, '--behind-proxy'], { cwd, env, stdio: ['ignore', 'ignore', 'inherit'] })
let browser
const problems = []

try {
  for (let i = 0; !(await fetch(`${base}/api/health`).then((r) => r.ok, () => false)); i++) {
    assert(i < 120, 'le portail ne répond pas')
    await new Promise((r) => setTimeout(r, 250))
  }
  browser = await chromium.launch({ executablePath: process.env.CHROMIUM || undefined })
  /** Un appareil neuf, avec ou sans lecteur d'empreinte. */
  const device = async (fingerprint, viewport = { width: 1280, height: 860 }) => {
    const context = await browser.newContext({ viewport, locale: 'fr-FR', deviceScaleFactor: process.env.CAPTURES ? 2 : 1 })
    const page = await context.newPage()
    page.setDefaultTimeout(30000)
    page.on('pageerror', (e) => problems.push(`erreur : ${e.message}`))
    page.on('response', (r) => r.status() >= 500 && problems.push(`${r.status()} ${r.url()}`))
    page.on('dialog', (d) => d.accept())
    if (fingerprint) {
      const cdp = await context.newCDPSession(page)
      await cdp.send('WebAuthn.enable')
      await cdp.send('WebAuthn.addVirtualAuthenticator', {
        options: { protocol: 'ctap2', transport: 'internal', hasResidentKey: true, hasUserVerification: true, isUserVerified: true, automaticPresenceSimulation: true },
      })
    }
    return page
  }
  const button = (page, name) => page.getByRole('button', { name, exact: true })
  const shot = (page, name) => process.env.CAPTURES && page.screenshot({ path: join(process.env.CAPTURES, `${name}.png`) })
  const menu = async (page, name) => {
    await page.locator('button[title*="rofil"], button[aria-label*="rofil"]').first().click()
    await button(page, name).click()
  }
  const step = (name) => console.log(`  ✓ ${name}`)
  const link = (page) => page.getByTestId('lien-invitation').innerText()

  const stranger = await device(false)
  await stranger.goto(base)
  await stranger.getByText('Accès sur invitation').waitFor()
  assert.equal(await stranger.locator('input[type=password]').count(), 0)
  await shot(stranger, '1-sans-invitation')
  step('sans invitation : aucun champ de connexion')

  const owner = await device(true)
  await owner.goto(ownerUrl)
  await button(owner, 'Activer cet appareil').waitFor()
  assert(!owner.url().includes('invitation'), 'le lien reste dans la barre d’adresse')
  await button(owner, 'Activer cet appareil').click()
  await owner.getByText('Votre code de secours').waitFor()
  await owner.getByRole('checkbox').check()
  await button(owner, 'Continuer').click()
  await button(owner, 'Protéger cet appareil').click()
  await menu(owner, 'Cabinets invités')
  await owner.getByLabel('Nom du cabinet').fill('Cabinet Martin')
  await owner.getByLabel("Nom de l'expert-comptable").fill('Marie Martin')
  await button(owner, 'Inviter le cabinet').click()
  const accountantUrl = await link(owner)
  step('propriétaire : lien, empreinte, invitation d’un cabinet')

  const accountant = await device(false)
  await accountant.goto(accountantUrl)
  await button(accountant, 'Activer cet appareil').waitFor()
  await shot(accountant, '2-lien-ouvert')
  await button(accountant, 'Activer cet appareil').click()
  await accountant.getByRole('checkbox').check()
  await shot(accountant, '3-code-de-secours')
  await button(accountant, 'Continuer').click()
  await accountant.waitForFunction(() => !document.body.innerText.includes('code de secours'))
  const created = await accountant.evaluate(() =>
    fetch('/api/companies', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: 'Boulangerie Durand', siren: '732829320', siret: '', initial_millesime: 2026 }),
    }).then((r) => r.status)
  )
  assert.equal(created, 200)
  await accountant.reload()
  await menu(accountant, 'Comptes du cabinet')
  await accountant.getByLabel('Nom et prénom').fill('Paul Durand')
  await accountant.getByLabel('Rôle', { exact: true }).selectOption('DIRIGEANT')
  await accountant.locator('form').getByText('Boulangerie Durand').click()
  await button(accountant, 'Inviter').click()
  const clientUrl = await link(accountant)
  await shot(accountant, '4-comptes-du-cabinet')
  step('expert-comptable : entrée, dossier, invitation d’un client')

  const client = await device(true, { width: 390, height: 780 })
  await client.goto(clientUrl)
  await button(client, 'Activer cet appareil').click()
  await button(client, 'Protéger cet appareil').waitFor()
  await shot(client, '5-protection')
  await button(client, 'Protéger cet appareil').click()
  await client.getByText('Boulangerie Durand').first().waitFor()
  await client.context().clearCookies({ name: /zlc_session/ })
  await client.reload()
  await client.getByText('ZLCompta est verrouillé').waitFor()
  await shot(client, '6-verrouille')
  await button(client, 'Ouvrir').click()
  await client.getByText('Boulangerie Durand').first().waitFor()
  step('client : espace client, puis réouverture par empreinte')

  await accountant.context().clearCookies({ name: /zlc_session/ })
  await accountant.reload()
  await accountant.locator('button[title*="rofil"], button[aria-label*="rofil"]').first().waitFor()
  step('appareil reconnu : réouverture sans rien saisir')

  await stranger.goto(clientUrl)
  await stranger.getByRole('alert').waitFor()
  assert.equal(await button(stranger, 'Activer cet appareil').count(), 0)
  step('lien déjà utilisé : refusé')

  await owner.reload()
  await menu(owner, 'Cabinets invités')
  await owner.getByRole('cell', { name: 'Paul Durand' }).waitFor()
  assert(!(await owner.locator('body').innerText()).includes('Boulangerie Durand'))
  await shot(owner, '7-proprietaire')
  step('propriétaire : voit les personnes, pas les dossiers')

  // Le propriétaire ouvre par erreur le lien d'un cabinet : son propre accès reste intact
  await owner.goto(accountantUrl)
  await owner.getByRole('alert').waitFor()
  await button(owner, 'Aller vers Démonstration').click()
  await owner.locator('button[title*="rofil"], button[aria-label*="rofil"]').first().waitFor()
  step('changement d’espace dans le même navigateur')
  assert.deepEqual(problems, [])
} finally {
  await browser?.close()
  await new Promise((done) => {
    portal.once('exit', done)
    portal.kill()
  })
  rmSync(data, { recursive: true, force: true })
}
