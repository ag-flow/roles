// Action Komodo `deploy-uat` : prépare la stack uat de n'importe quel projet.
//
// S'installe UNE fois dans Komodo (Actions > New), puis sert à tous les projets.
// Arguments : { repo: "org/projet", ref: "main", path: "deploy/komodo/x.toml",
//               server: "<serveur Komodo>",
//               values: { VARIABLE_FOURNIE: "..." } }
// Crée les variables manquantes, puis crée ou met à jour la stack. Ne déploie pas.
// La stack s'appelle <projet>-uat, d'après le nom du dépôt.
// `ref` : branche ou commit où lire `path`. GitHub peut servir une branche avec
// quelques minutes de retard, un commit jamais.
// `komodo`, `ARGS` et `TOML` sont fournis par Komodo.
//
// deploy-dev.ts et deploy-uat.ts ne diffèrent que par cet en-tête : Komodo ne
// sait pas partager du code entre deux Actions. Un test le vérifie.

const ENVIRONMENT = "uat";
// --- partie commune ---
// Écrit ainsi car Komodo interpole aussi le texte de l'Action.
const OPENING = "[".repeat(2);
const { repo, ref, path, server, values = {} } = ARGS;

function check(name, value, pattern) {
  if (typeof value !== "string" || !pattern.test(value) || value.includes("..")) {
    throw new Error(`argument ${name} absent ou invalide`);
  }
}
check("repo", repo, /^[\w.-]+\/[\w.-]+$/);
check("ref", ref, /^[\w.\/-]+$/);
check("path", path, /^[\w.\/-]+\.toml$/);
if (server !== undefined) check("server", server, /^[\w.-]+$/);

function randomBytes(size) {
  return crypto.getRandomValues(new Uint8Array(size));
}

function resolveValue(name, kind) {
  if (kind === "INPUT") {
    // `$`, `#`, espaces et guillemets changeraient de sens dans le .env de compose.
    if (!/^[\w.~:\/@%+=,!-]+$/.test(values[name] ?? "")) {
      throw new Error(`${name} : à passer dans values (lettres, chiffres et ._~:/@%+=,!-)`);
    }
    return values[name];
  }
  const [, format, size] = kind.match(/^(HEX|BASE64)-(\d{1,3})$/) ?? [];
  if (!format || Number(size) < 12) {
    throw new Error(`${name} : type ${kind} inconnu (INPUT, HEX-n ou BASE64-n, n >= 12)`);
  }
  const bytes = randomBytes(Number(size));
  return format === "HEX"
    ? Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("")
    : btoa(String.fromCharCode(...bytes)).replaceAll("+", "-").replaceAll("/", "_");
}

const url = `https://raw.githubusercontent.com/${repo}/${ref}/${path}`;
const response = await fetch(url);
if (!response.ok) throw new Error(`${url} : HTTP ${response.status}`);
const stacks = TOML.parse(await response.text()).stack ?? [];
if (stacks.length !== 1) throw new Error("le fichier doit déclarer exactement une stack");
const { description = "", config } = stacks[0];
// Sans ce contrôle, un projet pourrait déployer le code d'un autre dépôt.
if (config.repo !== repo) throw new Error(`le fichier vise ${config.repo}, pas ${repo}`);

const project = repo.split("/")[1].toLowerCase();
const stackName = `${project}-${ENVIRONMENT}`;
const projectPrefix = `${project.toUpperCase().replaceAll(/[^A-Z0-9]/g, "_")}_`;
// Dev n'a pas de suffixe : ses variables existaient avant les autres
// environnements, et changer leur nom changerait les secrets d'une base en place.
const prefix = ENVIRONMENT === "dev" ? projectPrefix : `${projectPrefix}${ENVIRONMENT.toUpperCase()}_`;
if (!server && !config.server) throw new Error("argument server absent, et aucun serveur dans le fichier");
const servers = (await komodo.read("ListServers", {})).map((s) => s.name);
if (!servers.includes(server ?? config.server)) {
  throw new Error(`serveur ${server ?? config.server} inconnu, noms exacts : ${servers.join(", ")}`);
}
const known = new Map((await komodo.read("ListVariables", {})).map((v) => [v.name, v.value]));
const existing = (await komodo.read("ListStacks", {})).find((s) => s.name === stackName);

// Tout est résolu avant la première écriture : une consigne fautive ne laisse
// pas Komodo à moitié préparé.
const missing = [];
const changed = [];
function addMissing(name, kind) {
  const value = resolveValue(name, kind);
  missing.push({ name, kind, value });
  known.set(name, value);
}
const environment = config.environment.split("\n").map((line) => {
  if (line.trim().startsWith("#") || !line.includes(OPENING)) return line;
  const [, key, name, kind] = line.match(/^\s*(\w+)\s*=\s*\[\[(\w+):([A-Z0-9-]+)\]\]\s*$/) ?? [];
  // Komodo laisse tel quel ce qu'il ne résout pas : le service démarrerait
  // avec ce texte pour mot de passe.
  if (!name) throw new Error(`référence illisible : ${line.split("=")[0].trim()}`);
  // Le préfixe empêche un projet, ou un environnement, de lire les secrets d'un autre.
  if (!name.startsWith(prefix) || (ENVIRONMENT === "dev" && name.startsWith(`${prefix}UAT_`))) {
    throw new Error(`${name} : variable d'un autre projet ou environnement (préfixe ${prefix})`);
  }
  // Seule une valeur fournie peut changer : un secret régénéré couperait
  // l'accès à la base en place.
  if (known.has(name) && kind === "INPUT" && values[name] !== undefined && values[name] !== known.get(name)) {
    const value = resolveValue(name, kind);
    changed.push({ name, value });
    known.set(name, value);
  } else if (known.has(name)) {
    console.log(`variable ${name} : déjà là, gardée`);
  } else {
    addMissing(name, kind);
  }
  // La référence, pas la valeur : la configuration de la stack resterait sinon
  // lisible avec le secret en clair.
  return `${key} = ${OPENING}${name}]]`;
}).join("\n");

// Une fausse signature suffirait à redéployer : le secret du webhook n'est donc
// jamais laissé vide ni choisi à la main.
const webhookSecret = `${prefix}WEBHOOK_SECRET`;
if (!known.has(webhookSecret)) addMissing(webhookSecret, "HEX-32");
if (!known.get(webhookSecret)) throw new Error(`${webhookSecret} : variable vide, à supprimer`);

for (const { name, value } of changed) {
  await komodo.write("UpdateVariableValue", { name, value });
  console.log(`variable ${name} : remplacée par ${value}`);
}
for (const { name, kind, value } of missing) {
  await komodo.write("CreateVariable", {
    name,
    value,
    description: `Stack ${stackName}`,
    is_secret: kind !== "INPUT",
  });
  console.log(`variable ${name} : créée`);
}

const full = {
  // Remis à vide : ces modes, réglés à la main, passeraient avant le dépôt.
  linked_repo: "",
  files_on_host: false,
  file_contents: "",
  // Réglages par défaut de tout projet ; son TOML peut les changer.
  poll_for_updates: true,
  auto_update: true,
  webhook_enabled: true,
  webhook_force_deploy: true,
  // Seulement les images sans tag et inutilisées : jamais `-a`, qui effacerait
  // aussi celles des autres stacks du serveur. `|| true` : un nettoyage raté ne
  // doit pas faire passer un déploiement réussi pour un échec.
  post_deploy: { path: "", command: "docker image prune -f || true", shell_mode: true },
  ...config,
  server: server ?? config.server,
  environment,
  // Valeur et non référence : Komodo n'interpole pas ce champ.
  webhook_secret: known.get(webhookSecret),
};
if (existing) {
  await komodo.write("UpdateStack", { id: existing.id, config: full });
} else {
  await komodo.write("CreateStack", { name: stackName, config: full });
}
console.log(`stack ${stackName} : ${existing ? "mise à jour" : "créée"} ${description}`.trim());
