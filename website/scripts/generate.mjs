// Génère les parties de la documentation qui se déduisent du code, avant chaque build :
//   - src/generated/meta.json                      version de l'app : dernière GitHub Release publiée
//                                                  (repli : frontend/package.json)
//   - src/content/docs/concepts/glossaire.md       depuis GLOSSARY.md
//   - src/content/docs/ia/connecteur-mcp.md        depuis docs/MCP.md (une seule source à maintenir)
//   - src/content/docs/ia/outils-mcp.md            depuis backend/app/mcp_server/tools.py et tools_entreprise.py
//   - src/content/docs/reference/nouveautes.md     depuis les GitHub Releases
//   - src/content/docs/reference/api.md            depuis le schéma OpenAPI (si le backend s'importe)
// Les fichiers générés sont ignorés par git : ne les modifiez pas à la main.
import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const site = resolve(here, '..');
const root = resolve(site, '..');
const docs = join(site, 'src/content/docs');
const REPO = process.env.DOCS_REPO || 'zadio205/zlcompta';
const GEN = '<!-- Fichier généré par website/scripts/generate.mjs : ne pas modifier à la main. -->';

const write = (rel, text) => {
  const p = join(site, rel);
  mkdirSync(dirname(p), { recursive: true });
  writeFileSync(p, text);
  console.log(`  ✓ ${rel}`);
};
const yaml = (s) => JSON.stringify(String(s));
const cell = (s) => String(s ?? '').replace(/\|/g, '\\|').replace(/\n+/g, ' ');
const python = () => {
  const venv = join(root, 'backend/.venv/bin/python');
  return process.env.DOCS_PYTHON || (existsSync(venv) ? venv : 'python3');
};
const frDate = (iso) =>
  new Date(iso).toLocaleDateString('fr-FR', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'Indian/Reunion' });

console.log('Génération de la documentation ZLCompta…');

// 1. Version ------------------------------------------------------------------------
// La version affichée est celle de la dernière Release publiée sur GitHub : elle suit
// donc chaque publication, même si frontend/package.json n'a pas été incrémenté.
const releases = await (async () => {
  let releases = null;
  try {
    const headers = { Accept: 'application/vnd.github+json', 'User-Agent': 'zlcompta-docs' };
    if (process.env.GITHUB_TOKEN) headers.Authorization = `Bearer ${process.env.GITHUB_TOKEN}`;
    const r = await fetch(`https://api.github.com/repos/${REPO}/releases?per_page=100`, { headers });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    releases = (await r.json()).filter((x) => !x.draft);
  } catch (e) {
    try {
      // Repli : CLI GitHub authentifiée (poste de développement).
      releases = JSON.parse(execFileSync('gh', ['api', `repos/${REPO}/releases?per_page=100`], { stdio: ['ignore', 'pipe', 'ignore'] }).toString()).filter((x) => !x.draft);
    } catch {
      console.warn(`  ! Releases GitHub indisponibles (${e.message}) : page Nouveautés minimale.`);
    }
  }
  return releases;
})();
const pkgVersion = JSON.parse(readFileSync(join(root, 'frontend/package.json'), 'utf8')).version;
const latest = (releases || [])
  .filter((r) => !r.prerelease && r.published_at)
  .sort((a, b) => b.published_at.localeCompare(a.published_at))[0];
const version = process.env.DOCS_VERSION?.replace(/^v/, '') || latest?.tag_name.replace(/^v/, '') || pkgVersion;
if (latest && latest.tag_name.replace(/^v/, '') !== pkgVersion) {
  console.warn(`  ! frontend/package.json indique ${pkgVersion}, la dernière Release est ${latest.tag_name} : la doc affiche ${version}.`);
}
write('src/generated/meta.json', JSON.stringify({ version, generatedAt: new Date().toISOString() }, null, 2) + '\n');

// 2. Glossaire ------------------------------------------------------------------------
{
  const src = readFileSync(join(root, 'GLOSSARY.md'), 'utf8').split('\n');
  const body = src
    .filter((l, i) => !(i === 0 && l.startsWith('# ')))
    .map((l) => l.replace(/^\*\*(.+?)\*\*:\s*$/, '### $1').replace(/^_Avoid_:\s*(.*)$/, '_À éviter : $1_'))
    .join('\n')
    .trim();
  write(
    'src/content/docs/concepts/glossaire.md',
    `---\ntitle: Glossaire complet\ndescription: Vocabulaire canonique de ZLCompta, repris automatiquement de GLOSSARY.md.\nsidebar:\n  order: 9\n  badge: { text: auto, variant: success }\n---\n${GEN}\n\n:::note\nCette page reprend le fichier [GLOSSARY.md](https://github.com/${REPO}/blob/main/GLOSSARY.md) du dépôt à chaque publication. Les termes « à éviter » ne doivent apparaître ni dans l'interface ni dans la documentation.\n:::\n\n${body}\n`,
  );
}

// 3. Outils MCP -----------------------------------------------------------------------
{
  const read = (file) => JSON.parse(execFileSync(python(), [
    '-I', join(here, 'gen_mcp.py'),
    join(root, 'backend/app/mcp_server', file),
    join(root, 'backend/app/mcp_server/security.py'),
  ]).toString());
  const { outils, perimetres } = read('tools.py');
  const { outils: business } = read('tools_entreprise.py');
  const short = (s) => s.replace('zlcompta:', '');
  const effet = { READ: 'Lecture seule', WRITE: 'Écriture', WRITE_IDEMPOTENT: 'Écriture (rejouable)', WRITE_DESTRUCTIVE: 'Écriture (annule une action)' };
  const groups = Object.keys(perimetres).map((p) => ({ p, list: outils.filter((t) => t.perimetre === p) }));
  let md = `---\ntitle: Référence des ${outils.length} outils MCP\ndescription: Liste générée depuis le code des outils que le Connecteur IA met à disposition des assistants.\nsidebar:\n  order: 3\n  badge: { text: auto, variant: success }\n---\n${GEN}\n\n`;
  md += `:::note\nCette page est produite à partir de \`backend/app/mcp_server/tools.py\` à chaque publication : un outil ajouté dans le code y apparaît sans rien écrire. Les ${business.length} outils propres à la [version entreprise](../../entreprise/version-entreprise/) sont [en fin de page](#version-entreprise). Pour connecter un assistant, voir [Connecteur IA (MCP)](../connecteur-mcp/).\n:::\n\n`;
  md += `| Périmètre | Ce qu'il autorise | Outils |\n|---|---|---|\n`;
  for (const g of groups) md += `| \`${short(g.p)}\` | ${cell(perimetres[g.p])} | ${g.list.length} |\n`;
  const describe = (list, scope = () => '') => {
    for (const t of list) {
      md += `\n### \`${t.nom}\`\n\n**${t.titre}** · ${scope(t)}${effet[t.annotations] || t.annotations}\n\n${t.description}\n`;
      if (t.parametres.length) {
        md += `\n| Paramètre | Type | Obligatoire | Défaut |\n|---|---|---|---|\n`;
        for (const a of t.parametres) md += `| \`${a.nom}\` | \`${cell(a.type)}\` | ${a.obligatoire ? 'oui' : 'non'} | ${a.defaut == null ? '' : '`' + cell(a.defaut) + '`'} |\n`;
      }
    }
  };
  for (const g of groups) {
    md += `\n## Périmètre ${short(g.p)}\n`;
    describe(g.list);
  }
  md += `\n## Version entreprise\n\nCes outils remplacent la plupart de ceux du cabinet quand ZLCompta est en version entreprise.\n`;
  describe(business, (t) => `Périmètre ${short(t.perimetre)} · `);
  write('src/content/docs/ia/outils-mcp.md', md);
}

// 3 bis. Connecteur IA : docs/MCP.md reste la source unique ---------------------------
{
  let src = readFileSync(join(root, 'docs/MCP.md'), 'utf8');
  src = src.replace(/^# .*\n+/, '');
  // La liste des outils est remplacée par la référence générée depuis le code.
  src = src.replace(/## 4\. Outils disponibles[\s\S]*?(?=\n## )/, '## 4. Outils disponibles\n\nLa liste complète, avec les paramètres de chaque outil, est générée depuis le code : voir la [référence des outils MCP](../outils-mcp/). Deux *prompts* sont aussi fournis : `reviser_compte` et `apurer_471`.\n');
  src = src.replace(/\]\(docs\/MCP\.md\)/g, '](./)');
  write(
    'src/content/docs/ia/connecteur-mcp.md',
    `---\ntitle: Connecteur IA (MCP)\ndescription: Connecter Claude, ChatGPT, Mistral, Gemini, GLM et tout assistant compatible MCP à ZLCompta.\nsince: v0.0.1\nsidebar:\n  order: 2\n---\n${GEN}\n\n:::note\nCette page reprend [docs/MCP.md](https://github.com/${REPO}/blob/main/docs/MCP.md) du dépôt : c'est ce fichier qu'il faut modifier.\n:::\n\nDans l'application, le bouton **Connecteur IA** de la barre du haut permet de créer et révoquer les clés d'accès et de voir les dernières actions des assistants.\n\n${src}`,
  );
}

// 4. Nouveautés (GitHub Releases) -----------------------------------------------------
{
  let md = `---\ntitle: Nouveautés\ndescription: Historique des versions de ZLCompta, repris des notes de publication GitHub.\nsidebar:\n  order: 1\n  badge: { text: auto, variant: success }\ntableOfContents:\n  maxHeadingLevel: 2\n---\n${GEN}\n\n`;
  md += `Version actuelle : **${version}**. Chaque version publiée sur [GitHub Releases](https://github.com/${REPO}/releases) apparaît ici automatiquement, avec ses notes de publication.\n`;
  if (releases?.length) {
    for (const rel of releases) {
      const body = (rel.body || '').trim().replace(/^(#{1,4}) /gm, '#$1 ').replace(/\r/g, '');
      md += `\n## ${rel.tag_name}${rel.prerelease ? ' (préversion)' : ''}\n\n_${cell(rel.name || rel.tag_name)} · publiée le ${frDate(rel.published_at)}_ · [Télécharger](${rel.html_url})\n\n${body || 'Pas de notes de publication.'}\n`;
    }
  } else {
    md += `\nLa liste des versions n'a pas pu être récupérée lors de cette génération. Consultez [GitHub Releases](https://github.com/${REPO}/releases).\n`;
  }
  write('src/content/docs/reference/nouveautes.md', md);
}

// 5. API REST (OpenAPI) ---------------------------------------------------------------
{
  let spec = null;
  try {
    spec = JSON.parse(
      execFileSync(python(), [join(here, 'gen_openapi.py'), join(root, 'backend')], { stdio: ['ignore', 'pipe', 'pipe'], maxBuffer: 64 << 20 }).toString(),
    );
  } catch (e) {
    console.warn('  ! Schéma OpenAPI indisponible (dépendances du backend non installées) : page API minimale.');
  }
  let md = `---\ntitle: API REST\ndescription: Routes de l'API locale FastAPI de ZLCompta, générées depuis le schéma OpenAPI.\nsidebar:\n  order: 2\n  badge: { text: auto, variant: success }\ntableOfContents:\n  maxHeadingLevel: 2\n---\n${GEN}\n\n`;
  md += `L'interface de ZLCompta parle à une API locale FastAPI (\`http://127.0.0.1:8000\`). Quand l'application tourne en développement, la documentation interactive est aussi disponible sur \`http://127.0.0.1:8000/docs\`.\n\n:::caution\nL'API n'a pas d'authentification : elle écoute uniquement sur la machine locale. Ne l'exposez jamais sur un réseau. Pour donner accès à un assistant IA, utilisez le [Connecteur IA (MCP)](../../ia/connecteur-mcp/), qui gère les clés et les périmètres.\n:::\n`;
  if (spec) {
    const byTag = new Map();
    for (const [path, ops] of Object.entries(spec.paths || {})) {
      for (const [method, op] of Object.entries(ops)) {
        if (!['get', 'post', 'put', 'patch', 'delete'].includes(method)) continue;
        const tag = op.tags?.[0] || 'Autres';
        if (!byTag.has(tag)) byTag.set(tag, []);
        byTag.get(tag).push({ method: method.toUpperCase(), path, summary: op.summary || '' });
      }
    }
    const total = [...byTag.values()].reduce((n, l) => n + l.length, 0);
    md += `\n${total} routes, regroupées par domaine.\n`;
    for (const [tag, list] of [...byTag.entries()].sort((a, b) => a[0].localeCompare(b[0], 'fr'))) {
      md += `\n## ${tag}\n\n| Méthode | Route | Rôle |\n|---|---|---|\n`;
      for (const o of list) md += `| ${o.method} | \`${cell(o.path)}\` | ${cell(o.summary)} |\n`;
    }
  } else {
    md += `\nLa liste des routes est générée lors de la publication, quand les dépendances du backend sont installées.\n`;
  }
  write('src/content/docs/reference/api.md', md);
}
console.log('Terminé.');
