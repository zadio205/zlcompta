// Portail web dans un vrai navigateur : du lien du propriétaire jusqu'au client, sans page de connexion.
// Usage : npm run build && node tests/portail.mjs   (CAPTURES=dossier pour garder les écrans)
import assert from 'node:assert/strict'
import { execFileSync, spawn } from 'node:child_process'
import { existsSync, mkdtempSync, rmSync } from 'node:fs'
import { createRequire } from 'node:module'
import { createServer } from 'node:net'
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

/** Boîte aux lettres d'essai : serveur SMTP minimal qui garde le texte des messages. */
const mails = []
const smtp = createServer((socket) => {
  let buffer = ''
  let inData = false
  const say = (line) => socket.write(`${line}\r\n`)
  say('220 essai')
  socket.on('error', () => {})
  socket.on('data', (chunk) => {
    buffer += chunk
    for (let end; (end = buffer.indexOf(inData ? '\r\n.\r\n' : '\r\n')) >= 0; ) {
      const part = buffer.slice(0, end)
      buffer = buffer.slice(end + (inData ? 5 : 2))
      if (inData) mails.push(part)
      inData = !inData && /^data/i.test(part)
      say(inData ? '354 ok' : /^quit/i.test(part) ? '221 fin' : '250 ok')
    }
  })
})
await new Promise((ready) => smtp.listen(0, '127.0.0.1', ready))

const env = {
  ...process.env,
  ZLCOMPTA_SMTP_HOST: '127.0.0.1',
  ZLCOMPTA_SMTP_PORT: String(smtp.address().port),
  ZLCOMPTA_MAIL_FROM: 'acces@exemple.fr',
  ZLCOMPTA_DATA_DIR: data, ZLCOMPTA_SITE: base, ZLCOMPTA_STATIC_DIR: join(root, 'frontend/dist'),
}
const cwd = join(root, 'backend')

const printed = execFileSync(python, ['server_entry.py', 'portail', 'lien-proprietaire', 'Zoé Propriétaire'], { cwd, env }).toString()
const ownerUrl = printed.match(/http\S+#invitation=\S+/)[0]
const ownerCode = printed.match(/ouverture du lien : (\d{6})/)[1]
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
  const FINGERPRINT = 'Utiliser mon empreinte ou mon visage'
  const step = (name) => console.log(`  ✓ ${name}`)
  const link = (page) => page.getByTestId('lien-invitation').innerText()

  const PIN = '402917'
  const choosePin = async (page) => {
    await page.getByLabel('Choisissez votre code personnel').fill(PIN)
    await page.getByLabel('Répétez ce code').fill(PIN)
    await button(page, 'Continuer').click()
    await page.getByLabel("Code d'activation").waitFor()
  }
  const activate = async (page, code) => {
    await page.getByLabel("Code d'activation").fill(code || mails.at(-1).match(/activation : (\d{6})/)[1])
    await button(page, 'Activer cet appareil').click()
  }

  const stranger = await device(false)
  await stranger.goto(base)
  await stranger.getByText('Accès sur invitation').waitFor()
  assert.equal(await stranger.locator('input[type=password]').count(), 0)
  await shot(stranger, '1-sans-invitation')
  step('sans invitation : aucun champ de connexion')

  const owner = await device(true)
  await owner.goto(ownerUrl)
  await button(owner, 'Continuer').waitFor()
  assert(!owner.url().includes('invitation'), 'le lien reste dans la barre d’adresse')
  await choosePin(owner)
  await activate(owner, ownerCode)
  await owner.getByText('Votre code de secours').waitFor()
  await owner.getByRole('checkbox').check()
  await button(owner, 'Continuer').click()
  await button(owner, FINGERPRINT).click()
  await menu(owner, 'Espaces invités')
  await owner.getByLabel('Nom du cabinet').fill('Cabinet Martin')
  await owner.getByLabel("Nom de l'expert-comptable").fill('Marie Martin')
  await owner.getByLabel('Email').fill('marie@exemple.fr')
  await button(owner, 'Inviter le cabinet').click()
  const accountantUrl = await link(owner)
  assert(mails.at(-1).replaceAll('=\r\n', '').replaceAll('=3D', '=').includes(accountantUrl), 'le lien n’est pas dans l’e-mail')
  step('propriétaire : lien, empreinte, invitation d’un cabinet')

  const accountant = await device(false)
  await accountant.goto(accountantUrl)
  await button(accountant, 'Continuer').waitFor()
  await shot(accountant, '2-code-personnel')
  await choosePin(accountant)
  await shot(accountant, '3-activation-par-mail')
  await activate(accountant)
  await accountant.getByRole('checkbox').check()
  await shot(accountant, '4-code-de-secours')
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
  await accountant.getByLabel('Email').fill('paul@exemple.fr')
  await accountant.getByLabel('Rôle', { exact: true }).selectOption('DIRIGEANT')
  await accountant.locator('form').getByText('Boulangerie Durand').click()
  await accountant.locator('form').getByLabel('Balance générale').check()
  await button(accountant, 'Inviter').click()
  const clientUrl = await link(accountant)
  await shot(accountant, '5-comptes-du-cabinet')
  step('expert-comptable : entrée, dossier, invitation d’un client')

  const client = await device(true, { width: 390, height: 780 })
  await client.goto(clientUrl)
  await choosePin(client)
  await activate(client)
  await button(client, FINGERPRINT).waitFor()
  await button(client, FINGERPRINT).click()
  await client.getByText('Boulangerie Durand').first().waitFor()
  await client.context().clearCookies({ name: /zlc_session/ })
  await client.reload()
  await client.getByText('ZLCompta est verrouillé').waitFor()
  await shot(client, '6-verrouille')
  await button(client, FINGERPRINT).click()
  await client.getByText('Boulangerie Durand').first().waitFor()
  await client.getByRole('heading', { name: 'Consulter ma comptabilité' }).waitFor()
  step('client : espace client et états choisis par le cabinet, puis réouverture par empreinte')

  await accountant.context().clearCookies({ name: /zlc_session/ })
  await accountant.reload()
  await accountant.getByLabel('Code personnel').fill('000111')
  await button(accountant, 'Ouvrir').click()
  await accountant.getByText('Il reste 4 essais').waitFor()
  await accountant.getByLabel('Code personnel').fill(PIN)
  await button(accountant, 'Ouvrir').click()
  await accountant.locator('button[title*="rofil"], button[aria-label*="rofil"]').first().waitFor()
  step('appareil reconnu : seul le code personnel est demandé')

  await stranger.goto(clientUrl)
  await stranger.getByRole('alert').waitFor()
  assert.equal(await button(stranger, 'Continuer').count(), 0)
  step('lien déjà utilisé : refusé')

  await owner.reload()
  await menu(owner, 'Espaces invités')
  await owner.getByRole('cell', { name: 'Paul Durand' }).waitFor()
  assert(!(await owner.locator('body').innerText()).includes('Boulangerie Durand'))
  await shot(owner, '7-proprietaire')
  step('propriétaire : voit les personnes, pas les dossiers')

  await owner.getByLabel("Type d'espace").selectOption('ENTREPRISE')
  assert.equal(await owner.getByLabel('Hébergement').count(), 0)
  await owner.getByLabel("Nom de l'entreprise").fill('Menuiserie Lafarge')
  await owner.getByLabel('Nom du dirigeant').fill('Paul Lafarge')
  await owner.getByLabel('Email').fill('paul.lafarge@exemple.fr')
  await button(owner, "Inviter l'entreprise").click()
  await owner.getByText('Entreprise (CRM)').waitFor()
  await shot(owner, '8-proprietaire-invite-une-entreprise')
  const businessUrl = await link(owner)

  const business = await device(false)
  await business.goto(businessUrl)
  await business.getByText('Votre espace réunit clients, devis').waitFor()
  await choosePin(business)
  await activate(business)
  await business.getByRole('checkbox').check()
  await button(business, 'Continuer').click()
  await shot(business, '9-entreprise-accueil')
  await button(business, 'Créer mon entreprise').click()
  const sheet = business.getByRole('dialog')
  await sheet.getByLabel('Nom de l’entreprise').fill('Menuiserie Lafarge')
  await sheet.getByLabel('SIREN').fill('552100554')
  await sheet.getByLabel('Adresse', { exact: true }).fill('1 rue de la Paix')
  await sheet.getByLabel('Code postal').fill('75002')
  await sheet.getByLabel('Ville').fill('Paris')
  await button(sheet, 'Créer mon entreprise').click()
  await business.locator('main').getByRole('heading', { name: 'Tableau de bord' }).waitFor()
  for (const label of ['Affaires', 'Clients', 'Agenda et tâches', 'Service après-vente', 'Devis et factures', 'Catalogue', 'Relances', 'Factures d’achat', 'Mon comptable', 'Mon entreprise', 'Tableau de bord']) {
    await button(business.locator('aside'), label).click()
    await business.locator('main').getByRole('heading', { level: 1, name: label }).waitFor()
  }
  await business.waitForLoadState('networkidle')
  await shot(business, '10-entreprise-tableau-de-bord')
  assert.equal(await button(business.locator('aside'), 'Saisie & Journaux').count(), 0)
  step('entreprise : lien, fiche créée, tous les écrans du CRM')

  await menu(business, 'Équipe et accès')
  await business.getByLabel('Nom et prénom').fill('Léa Atelier')
  await business.getByLabel('Email').fill('lea@exemple.fr')
  assert.deepEqual(await business.getByLabel('Rôle', { exact: true }).locator('option').allInnerTexts(), ["Membre de l'équipe", 'Administrateur'])
  assert.equal(await business.getByText('Dossiers visibles').count(), 0)
  await button(business, 'Inviter').click()
  const memberUrl = await link(business)
  await shot(business, '11-entreprise-equipe')
  const member = await device(false, { width: 390, height: 780 })
  await member.goto(memberUrl)
  await member.getByText('Vous rejoignez l’espace').waitFor()
  await choosePin(member)
  await activate(member)
  await member.locator('main').getByRole('heading', { name: 'Tableau de bord' }).waitFor()
  await shot(member, '12-entreprise-telephone')
  step('entreprise : un membre de l’équipe entre sur son téléphone')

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
  smtp.close()
  rmSync(data, { recursive: true, force: true })
}
