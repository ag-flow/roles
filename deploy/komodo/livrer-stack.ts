// Action Komodo `livrer-stack` : prépare la stack de n'importe quel projet.
//
// S'installe UNE fois dans Komodo (Actions > New), puis sert à tous les projets.
// Arguments : { repo: "org/projet", ref: "dev", path: "deploy/komodo/x.toml",
//               values: { VARIABLE_FOURNIE: "..." } }
// Crée les variables manquantes, puis crée ou met à jour la stack. Ne déploie pas.
// `ref` : branche ou commit où lire `path`. GitHub peut servir une branche avec
// quelques minutes de retard, un commit jamais.
// `komodo`, `ARGS` et `TOML` sont fournis par Komodo.

// Écrit ainsi car Komodo interpole aussi le texte de l'Action.
const OPENING = "[".repeat(2);
const { repo, ref, path, values = {} } = ARGS;

function check(name, value, pattern) {
  if (typeof value !== "string" || !pattern.test(value) || value.includes("..")) {
    throw new Error(`argument ${name} absent ou invalide`);
  }
}
check("repo", repo, /^[\w.-]+\/[\w.-]+$/);
check("ref", ref, /^[\w.\/-]+$/);
check("path", path, /^[\w.\/-]+\.toml$/);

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
const { name: stackName, description = "", config } = stacks[0];
// Sans ce contrôle, un projet pourrait déployer le code d'un autre dépôt.
if (config.repo !== repo) throw new Error(`le fichier vise ${config.repo}, pas ${repo}`);

const prefix = `${stackName.toUpperCase().replaceAll(/[^A-Z0-9]/g, "_")}_`;
const known = new Set((await komodo.read("ListVariables", {})).map((v) => v.name));
const existing = (await komodo.read("ListStacks", {})).find((s) => s.name === stackName);

// Tout est résolu avant la première écriture : une consigne fautive ne laisse
// pas Komodo à moitié préparé.
const missing = [];
const environment = config.environment.split("\n").map((line) => {
  if (line.trim().startsWith("#") || !line.includes(OPENING)) return line;
  const [, key, name, kind] = line.match(/^\s*(\w+)\s*=\s*\[\[(\w+):([A-Z0-9-]+)\]\]\s*$/) ?? [];
  // Komodo laisse tel quel ce qu'il ne résout pas : le service démarrerait
  // avec ce texte pour mot de passe.
  if (!name) throw new Error(`référence illisible : ${line.split("=")[0].trim()}`);
  // Le préfixe empêche un projet de lire les secrets d'un autre.
  if (!name.startsWith(prefix)) throw new Error(`${name} : préfixe ${prefix} attendu`);
  if (known.has(name)) {
    console.log(`variable ${name} : déjà là, gardée`);
  } else {
    missing.push({ name, kind, value: resolveValue(name, kind) });
    known.add(name);
  }
  // La référence, pas la valeur : la configuration de la stack resterait sinon
  // lisible avec le secret en clair.
  return `${key} = ${OPENING}${name}]]`;
}).join("\n");

for (const { name, kind, value } of missing) {
  await komodo.write("CreateVariable", {
    name,
    value,
    description: `Stack ${stackName}`,
    is_secret: kind !== "INPUT",
  });
  console.log(`variable ${name} : créée`);
}

// Remis à vide : ces modes, réglés à la main, passeraient avant le dépôt.
const full = { linked_repo: "", files_on_host: false, file_contents: "", ...config, environment };
if (existing) {
  await komodo.write("UpdateStack", { id: existing.id, config: full });
} else {
  await komodo.write("CreateStack", { name: stackName, config: full });
}
console.log(`stack ${stackName} : ${existing ? "mise à jour" : "créée"} ${description}`.trim());
