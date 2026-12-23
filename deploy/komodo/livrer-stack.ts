// Action Komodo `livrer-stack` : prépare la stack de n'importe quel projet.
//
// S'installe UNE fois dans Komodo (Actions > New), puis sert à tous les projets.
// Arguments : { repo: "org/projet", ref: "<commit>", path: "deploy/komodo/x.toml",
//               values: { VARIABLE_FOURNIE: "..." } }
// Crée les variables manquantes, puis crée ou met à jour la stack. Ne déploie pas.
// `ref` : préférer un commit à une branche, que GitHub sert avec un cache de
// quelques minutes.
// `komodo`, `ARGS` et `TOML` sont fournis par Komodo.

const FERNET = "openssl rand -base64 32 | tr '+/' '-_'";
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

// La consigne est reconnue, jamais exécutée : le fichier vient d'un dépôt et
// l'Action tourne avec les droits d'administration de Komodo.
function resolveValue(name, instruction) {
  if (instruction === FERNET) {
    return btoa(String.fromCharCode(...randomBytes(32))).replaceAll("+", "-").replaceAll("/", "_");
  }
  const hex = instruction.match(/^openssl rand -hex (\d{1,3})$/);
  if (hex && Number(hex[1]) >= 12) {
    return Array.from(randomBytes(Number(hex[1])), (b) => b.toString(16).padStart(2, "0")).join("");
  }
  if (instruction === "fournie") {
    // `$`, `#`, espaces et guillemets changeraient de sens dans le .env de compose.
    if (!/^[\w.~:\/@%+=,!-]+$/.test(values[name] ?? "")) {
      throw new Error(`${name} : à passer dans values (lettres, chiffres et ._~:/@%+=,!-)`);
    }
    return values[name];
  }
  throw new Error(`${name} : consigne absente ou inconnue au-dessus de la ligne`);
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
let previous = "";
for (const line of config.environment.split("\n").map((l) => l.trim())) {
  const reference = line.match(/=\s*\[\[(\w+)\]\]$/)?.[1];
  if (reference) {
    // Le préfixe empêche un projet de lire les secrets d'un autre.
    if (!reference.startsWith(prefix)) throw new Error(`${reference} : préfixe ${prefix} attendu`);
    const instruction = previous.startsWith("#") ? previous.slice(1).trim() : "";
    if (known.has(reference)) {
      console.log(`variable ${reference} : déjà là, gardée`);
    } else {
      missing.push({ reference, value: resolveValue(reference, instruction), instruction });
    }
  } else if (line.includes(OPENING) && !line.startsWith("#")) {
    // Komodo laisse tel quel ce qu'il ne résout pas : le service démarrerait
    // avec ce texte pour mot de passe.
    throw new Error(`référence illisible : ${line.split("=")[0].trim()}`);
  }
  previous = line;
}

for (const { reference, value, instruction } of missing) {
  await komodo.write("CreateVariable", {
    name: reference,
    value,
    description: `Stack ${stackName}`,
    is_secret: instruction !== "fournie",
  });
  console.log(`variable ${reference} : créée`);
}

// Remis à vide : ces modes, réglés à la main, passeraient avant le dépôt.
const full = { linked_repo: "", files_on_host: false, file_contents: "", ...config };
if (existing) {
  await komodo.write("UpdateStack", { id: existing.id, config: full });
} else {
  await komodo.write("CreateStack", { name: stackName, config: full });
}
console.log(`stack ${stackName} : ${existing ? "mise à jour" : "créée"} ${description}`.trim());
