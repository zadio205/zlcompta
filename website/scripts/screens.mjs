// Capture chaque écran de ZLCompta (données de démonstration) pour la documentation.
// Lancé par scripts/screens.sh, qui démarre l'API et l'interface.
import { createRequire } from 'node:module';
import sharp from 'sharp';
import { mkdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

// Playwright local au projet si présent, sinon installation globale (NODE_PATH).
const { chromium } = await import('playwright').catch(() => createRequire(import.meta.url)('playwright'));
const out = join(dirname(fileURLToPath(import.meta.url)), '../src/assets/screens');
mkdirSync(out, { recursive: true });
const URL = process.env.ZLC_UI_URL || 'http://127.0.0.1:5173';

// Libellé exact de la barre latérale → nom du fichier image.
export const SCREENS = [
  ['Portefeuille Cabinet', 'portefeuille'],
  ['Cockpit Financier', 'cockpit'],
  ['Fiche Client (Dossier)', 'fiche-client'],
  ['CRM Cabinet & Pipeline', 'crm'],
  ['Temps passés', 'temps-passes'],
  ['Tiers, Factures & Âgée', 'tiers'],
  ['Saisie & Journaux', 'saisie'],
  ['OCR Factures & GED', 'ged'],
  ['Banque & Règles', 'banque'],
  ['Balance N/N-1 & Grand Livre', 'balance'],
  ['Immobilisations & 5 PDF', 'immobilisations'],
  ['Emprunts, Analytique & Budget', 'emprunts'],
  ['Révision, TVA & Cut-Off', 'revision'],
  ['Bilan, CR, Clôture & FEC', 'etats'],
  ['Juridique annuel', 'juridique'],
  ['Liasse, Plaquette & EDI', 'liasse'],
  ['Factur-X PDF/A-3', 'facturx'],
  ['NDF/IK, Devises, Conso & LAB', 'gouvernance'],
  ['Benford & Chaîne PAF', 'audit'],
  ['Clôture Continue & Cash', 'cloture-continue'],
  ['Carbone & Bilan CARE', 'carbone'],
  ['Veille réglementaire', 'veille'],
];

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1, locale: 'fr-FR' });
const errors = [];
page.on('pageerror', (e) => errors.push(e.message));
await page.goto(URL, { waitUntil: 'networkidle' });
await page.waitForTimeout(1500);

let ok = 0;
for (const [label, file] of SCREENS) {
  try {
    await page.getByRole('button', { name: label, exact: true }).first().click({ timeout: 5000 });
    await page.waitForLoadState('networkidle');
    await page.waitForTimeout(1200);
    // WebP : ~10 fois plus léger que le PNG dans le dépôt.
    await sharp(await page.screenshot()).webp({ quality: 82 }).toFile(join(out, `${file}.webp`));
    ok++;
    console.log(`  ✓ ${file}.webp`);
  } catch (e) {
    console.warn(`  ! ${label} : ${e.message.split('\n')[0]}`);
  }
}
await browser.close();
if (errors.length) console.warn(`Erreurs JavaScript pendant la capture :\n  ${errors.join('\n  ')}`);
console.log(`${ok}/${SCREENS.length} écrans capturés.`);
if (ok < SCREENS.length) process.exitCode = 1;
