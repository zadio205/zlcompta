// @ts-check
// Site de documentation ZLCompta (Astro Starlight).
// L'adresse publique se règle sans toucher au code : variables DOCS_SITE et DOCS_BASE
// (dans le workflow GitHub Actions). Par défaut : GitHub Pages du dépôt.
import { defineConfig } from 'astro/config';
import starlight from '@astrojs/starlight';
import { existsSync, readFileSync } from 'node:fs';

// Version écrite par scripts/generate.mjs (dernière Release GitHub), repli sur package.json.
const readJson = (rel) => JSON.parse(readFileSync(new URL(rel, import.meta.url), 'utf8'));
const appVersion = existsSync(new URL('./src/generated/meta.json', import.meta.url))
  ? readJson('./src/generated/meta.json').version
  : readJson('../frontend/package.json').version;

const site = process.env.DOCS_SITE || 'https://zadio205.github.io';
// Mettre DOCS_BASE à « / » pour un domaine dédié (ex. docs.mondomaine.fr).
const base = process.env.DOCS_BASE || '/zlcompta';

export default defineConfig({
  site,
  base,
  integrations: [
    starlight({
      title: 'ZLCompta Docs',
      description: `Documentation de ZLCompta ${appVersion}, suite comptable, fiscale et cabinet (PCG ANC 2022-06).`,
      defaultLocale: 'root',
      locales: { root: { label: 'Français', lang: 'fr' } },
      logo: { src: './src/assets/logo.svg', replacesTitle: false },
      favicon: '/favicon.svg',
      customCss: ['./src/styles/zlcompta.css'],
      lastUpdated: true,
      editLink: { baseUrl: 'https://github.com/zadio205/zlcompta/edit/main/website/' },
      social: [{ icon: 'github', label: 'GitHub', href: 'https://github.com/zadio205/zlcompta' }],
      components: {
        PageTitle: './src/components/PageTitle.astro',
        SocialIcons: './src/components/SocialIcons.astro',
      },
      sidebar: [
        { label: 'Démarrer', items: [{ autogenerate: { directory: 'demarrer' } }] },
        { label: 'Concepts', items: [{ autogenerate: { directory: 'concepts' } }] },
        { label: 'Cabinet & relation client', items: [{ autogenerate: { directory: 'cabinet' } }] },
        { label: 'Version entreprise', items: [{ autogenerate: { directory: 'entreprise' } }] },
        { label: 'Production comptable', items: [{ autogenerate: { directory: 'production' } }] },
        { label: 'Révision, TVA & fiscalité', items: [{ autogenerate: { directory: 'revision' } }] },
        { label: 'Groupe & gouvernance', items: [{ autogenerate: { directory: 'gouvernance' } }] },
        { label: 'IA & automatisation', items: [{ autogenerate: { directory: 'ia' } }] },
        { label: 'Référence & nouveautés', items: [{ autogenerate: { directory: 'reference' } }] },
      ],
    }),
  ],
});
