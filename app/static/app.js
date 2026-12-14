"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const peso = (b) => b == null ? "–" : b < 1024 ? `${b} B` : b < 1048576 ? `${(b / 1024).toFixed(0)} kB` : `${(b / 1048576).toFixed(b < 10485760 ? 2 : 1)} MB`;
const pct = (x) => `${(x * 100).toFixed(0)} %`;
const fecha = (s) => s ? new Date(s * 1000).toLocaleDateString("es-ES") : "–";
const MINIATURA_PS = /\/\d+-[\w-]+\.(jpe?g|png|webp|gif)$/i;
const POR_PAGINA = 400;

const E = {
  sistema: null, perfiles: [], actual: null,
  listado: [], raizListado: "", seleccion: new Set(), limite: POR_PAGINA,
  sim: null, simSel: new Set(), cms: null,
};

// Modos de "Que hacer" y su explicacion. El servidor dice cuales sirven para la web conectada.
const MODOS = {
  mismo: "Recomprimir (mismo nombre y formato)",
  webp: "Crear copia WebP al lado (no toca el original)",
  wordpress: "Convertir a WebP y cambiar la web (WordPress)",
  contenido: "Convertir a WebP y cambiar la web (contenido)",
  estatica: "Convertir a WebP y cambiar la web (HTML, CSS y JS)",
};
const CAMBIAN_WEB = ["wordpress", "contenido", "estatica"];
const NOMBRES_CMS = { wordpress: "WordPress", prestashop: "PrestaShop", joomla: "Joomla", drupal: "Drupal", estatica: "Web estática" };
function explicacion(modo) {
  const cms = E.cms?.cms;
  if (modo === "wordpress") return `<p><b>Convertir en WordPress.</b> Cada imagen de la biblioteca pasa a WebP con todos sus tamaños, y la web
    se actualiza para usarla: contenido, Elementor, imagen destacada, widgets y opciones. La imagen conserva su número en la
    biblioteca. Para hacerlo, la herramienta sube un <b>ayudante temporal</b> a <code>wp-content/mu-plugins/</code>, lo usa y lo borra.
    No se cambian medidas.</p>`;
  if (modo === "contenido") return `<p><b>Convertir en ${esc(NOMBRES_CMS[cms] || "el CMS")}.</b> Para las imágenes que el contenido enlaza por su ruta:
    ${cms === "prestashop" ? "páginas CMS, descripciones de producto y categoría, banners y módulos" : cms === "joomla" ? "artículos, módulos y campos de imagen" : "contenidos y bloques"}.
    Se cambian sus rutas en la base de datos con un <b>ayudante temporal</b> que se sube a la raíz, lee la conexión del propio
    CMS (no hay que darnos acceso a la base de datos) y se borra al terminar.</p>
    <p class="nota">No se convierten las imágenes que nadie enlaza, las que un módulo usa solo por su nombre ni, en PrestaShop,
    las del catálogo (<code>img/p</code>, <code>img/c</code>...), que van con la regla del servidor.</p>`;
  if (modo === "estatica") return `<p><b>Convertir en una web estática.</b> Se cambian las rutas en los <code>.html</code>, <code>.css</code> y <code>.js</code>
    que enlazan cada imagen (relativas, desde la raíz o con el dominio). Copia de cada archivo antes de tocarlo. Sin ayudante.</p>
    <p class="nota">Se aplican todas las imágenes de la simulación juntas: los archivos se cambian de una vez.</p>`;
  return "";
}

// --- utilidades -------------------------------------------------------------------
async function api(ruta, cuerpo, metodo) {
  const r = await fetch(ruta, {
    method: metodo || (cuerpo ? "POST" : "GET"),
    headers: cuerpo ? { "Content-Type": "application/json" } : {},
    body: cuerpo ? JSON.stringify(cuerpo) : undefined,
  });
  let datos = null;
  try { datos = await r.json(); } catch { /* sin cuerpo */ }
  if (!r.ok) {
    const d = datos?.detail;
    throw new Error(typeof d === "string" ? d : Array.isArray(d) ? d.map((x) => x.msg).join(". ") : `Error ${r.status}`);
  }
  return datos;
}

let tAviso;
function aviso(msg, error = false) {
  const a = $("#aviso");
  a.textContent = msg; a.classList.toggle("error", error); a.classList.remove("oculto");
  clearTimeout(tAviso); tAviso = setTimeout(() => a.classList.add("oculto"), error ? 7000 : 3500);
}

function dialogo(titulo, html, { si = "Aceptar", no = "Cancelar", peligro = false } = {}) {
  return new Promise((ok) => {
    const d = $("#dlg");
    $("#dlgTitulo").textContent = titulo;
    $("#dlgCuerpo").innerHTML = html;
    $("#dlgSi").textContent = si; $("#dlgSi").className = peligro ? "btn peligro" : "btn";
    $("#dlgNo").textContent = no; $("#dlgNo").classList.toggle("oculto", !no);
    d.onclose = () => ok(d.returnValue === "si" ? ($("#dlgCuerpo input")?.value ?? true) : false);
    d.returnValue = ""; d.showModal();
    const campo = $("#dlgCuerpo input");
    if (campo) campo.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); d.close("si"); } };
    setTimeout(() => $("#dlgCuerpo input")?.focus(), 50);
  });
}

function relativa(ruta) {
  const raiz = E.raizListado.replace(/\/+$/, "");
  return raiz && ruta.startsWith(raiz + "/") ? ruta.slice(raiz.length + 1) : ruta;
}
function rutaHtml(ruta) {
  const r = relativa(ruta), i = r.lastIndexOf("/");
  return i < 0 ? esc(r) : `<span class="dir">${esc(r.slice(0, i + 1))}</span>${esc(r.slice(i + 1))}`;
}

// --- trabajos en segundo plano ------------------------------------------------------
let trabajoActual = null;
async function seguir(trabajo, titulo) {
  trabajoActual = trabajo.id;
  $("#progTitulo").textContent = titulo;
  $("#progBarra").style.width = "0";
  $("#progTexto").textContent = "Empezando...";
  $("#progreso").classList.remove("oculto");
  const resultados = [];
  try {
    for (;;) {
      const t = await api(`/api/trabajos/${trabajo.id}?desde=${resultados.length}`);
      resultados.push(...t.resultados);
      $("#progTexto").textContent = t.mensaje || "";
      $("#progBarra").style.width = t.total ? `${Math.round((t.hechos / t.total) * 100)}%` : "15%";
      if (t.estado !== "en_curso") {
        t.resultados = resultados;
        if (t.estado === "error") throw new Error(t.error);
        return t;
      }
      await new Promise((r) => setTimeout(r, 600));
    }
  } finally {
    $("#progreso").classList.add("oculto");
    trabajoActual = null;
  }
}
$("#progCancelar").onclick = () => trabajoActual && api(`/api/trabajos/${trabajoActual}/cancelar`, {});

// --- sistema y perfiles --------------------------------------------------------------
async function cargarSistema() {
  E.sistema = await api("/api/sistema");
  $("#sistema").innerHTML = `v${esc(E.sistema.version)} · ${esc(E.sistema.imagemagick.split(" ").slice(0, 2).join(" "))}`;
  $("#sshHosts").innerHTML = E.sistema.ssh_hosts.map((h) => `<option value="${esc(h)}">`).join("");
  $("#rutaCopias").innerHTML = `Copias y registro en <code>${esc(E.sistema.datos)}/copias</code>`;
}

async function cargarPerfiles() {
  E.perfiles = await api("/api/perfiles");
  const ul = $("#perfiles");
  ul.innerHTML = E.perfiles.length ? "" : `<li class="nota">Aún no hay proyectos.</li>`;
  for (const p of E.perfiles) {
    const li = document.createElement("li");
    li.classList.toggle("activo", E.actual?.nombre === p.nombre);
    li.innerHTML = `<span class="punto ${p.conectado ? "on" : ""}"></span>
      <div style="flex:1;min-width:0"><div class="n">${esc(p.nombre)}</div>
      <div class="h">${p.tipo === "local" ? "Carpeta local" : `${p.tipo === "ftp" ? (p.tls === "no" ? "FTP · " : "FTPS · ") : "SSH · "}${esc((p.usuario ? p.usuario + "@" : "") + p.host)}`}</div></div>
      <button class="mini" title="Editar" data-ed>✎</button><button class="mini" title="Borrar proyecto" data-del>✕</button>`;
    li.onclick = (ev) => {
      if (ev.target.closest("[data-ed]")) return editarPerfil(p);
      if (ev.target.closest("[data-del]")) return borrarPerfil(p);
      abrirPerfil(p);
    };
    ul.appendChild(li);
  }
}

function editarPerfil(p) {
  const f = $("#formPerfil");
  f.reset();
  $("#tituloForm").textContent = p ? "Editar proyecto" : "Nuevo proyecto";
  if (p) for (const [k, v] of Object.entries(p)) if (f.elements[k]) f.elements[k].value = v ?? "";
  if (!f.elements.tls.value) f.elements.tls.value = "explicito";
  f.elements.nombre.readOnly = !!p;
  f.classList.remove("oculto");
  tipoForm();
}
function tipoForm() {
  const f = $("#formPerfil").elements, tipo = f.tipo.value;
  $(".remoto").classList.toggle("oculto", tipo === "local");
  $$(".solo-ssh").forEach((e) => e.classList.toggle("oculto", tipo !== "sftp"));
  $$(".solo-ftp").forEach((e) => e.classList.toggle("oculto", tipo !== "ftp"));
  $(".aviso-ftp").classList.toggle("oculto", tipo !== "ftp" || f.tls.value !== "no");
  f.puerto.placeholder = tipo === "ftp" ? "21" : "22";
}
$("#formPerfil").elements.tipo.onchange = tipoForm;
$("#formPerfil").elements.tls.onchange = tipoForm;
$("#nuevoPerfil").onclick = () => editarPerfil(null);
$("#cancelarPerfil").onclick = () => $("#formPerfil").classList.add("oculto");
$("#formPerfil").onsubmit = async (ev) => {
  ev.preventDefault();
  const datos = Object.fromEntries(new FormData(ev.target));
  datos.puerto = datos.puerto ? Number(datos.puerto) : null;
  try {
    await api("/api/perfiles", datos);
    ev.target.classList.add("oculto");
    await cargarPerfiles();
    aviso("Proyecto guardado");
  } catch (e) { aviso(e.message, true); }
};

async function borrarPerfil(p) {
  const ok = await dialogo("Quitar proyecto", `<p>Se quita <b>${esc(p.nombre)}</b> de la lista. No se toca el servidor y se conservan sus copias y su historial.</p>`, { si: "Quitar", peligro: true });
  if (!ok) return;
  await api(`/api/perfiles/${encodeURIComponent(p.nombre)}`, null, "DELETE");
  if (E.actual?.nombre === p.nombre) { E.actual = null; $("#trabajo").classList.add("oculto"); $("#vacio").classList.remove("oculto"); }
  cargarPerfiles();
}

async function conectar(p, contrasena) {
  const r = await api("/api/conectar", { perfil: p.nombre, contrasena });
  if (r.ok) { ponerCms(r.cms); E.restos = r.restos_quitados || []; return true; }
  if (r.host_desconocido) {
    const h = r.host_desconocido;
    const ok = await dialogo("Servidor nuevo", `<p>Es la primera vez que te conectas a <b>${esc(h.host)}</b>.
      Comprueba que la huella coincide con la del servidor${h.protocolo === "ftp" ? " (la ves en FileZilla al conectar o te la da el hosting)" : ""}:</p>
      <p><code>${esc(h.tipo)} ${esc(h.huella)}</code></p>`, { si: "Confiar y conectar" });
    if (!ok) return false;
    await api("/api/confiar", h);
    return conectar(p, contrasena);
  }
  return false;
}

async function abrirPerfil(p) {
  E.actual = p;
  $("#docsSueltos").classList.add("oculto");
  $("#vacio").classList.add("oculto");
  $("#trabajo").classList.remove("oculto");
  $("#nombreProyecto").textContent = p.nombre;
  if (E.raizListado && !E.listado.length) E.raizListado = "";
  $("#raiz").value = p.raiz || "";
  pintarAtajos();
  resetListado(); resetSim();
  estadoConexion(p.conectado);
  ponerCms(null);
  if (p.conectado) api(`/api/cms/${encodeURIComponent(p.nombre)}`).then(ponerCms).catch(() => {});
  cargarPerfiles();
  if (!p.conectado) {
    try {
      const pedir = (m) => dialogo("Contraseña", `<p>${m} <b>${esc(p.usuario || p.host)}</b>. Solo se usa en esta sesión, no se guarda.</p>
          <label>Contraseña<input type="password" autocomplete="off"></label>`, { si: "Conectar" });
      let ok;
      if (p.tipo === "ftp") {
        const c = await pedir("Contraseña FTP de");
        if (c === false) return;
        ok = await conectar(p, c);
      } else {
        try { ok = await conectar(p); }
        catch (e) {
          if (p.tipo !== "sftp" || !/Autenticaci/.test(e.message)) throw e;
          const c = await pedir("El servidor pide contraseña para");
          if (!c) return;
          ok = await conectar(p, c);
        }
      }
      if (ok) { p.conectado = true; estadoConexion(true); cargarPerfiles(); aviso(E.restos?.length ? `Conectado. He quitado ${E.restos.length} ayudante(s) temporal(es) que quedaron de otra vez` : "Conectado"); await asistirRaiz(); }
    } catch (e) { aviso(e.message, true); }
  }
  cargarLotes();
}
function ponerCms(cms) {
  E.cms = cms;
  const pill = $("#cmsDetectado");
  pill.classList.toggle("oculto", !cms);
  if (cms) {
    pill.textContent = `${cms.nombre}${cms.version ? " " + cms.version : ""}${cms.forzado ? " · elegido a mano" : ""}`;
    pill.title = cms.forzado ? `Detectado: ${cms.detectado}. Lo has fijado en el proyecto.` : "Detectado al conectar, mirando los archivos de la raíz.";
  }
  const sel = $("#aModo"), antes = sel.value;
  const modos = cms?.modos || ["mismo", "webp"];
  sel.innerHTML = modos.map((m) => `<option value="${m}">${esc(MODOS[m])}</option>`).join("");
  if (modos.includes(antes)) sel.value = antes;
  const ps = cms?.cms === "prestashop";
  $("#tarjetaCatalogo").classList.toggle("oculto", !ps);
  if (ps) $("#notaCatalogo").textContent = cms.webp_nativo
    ? "Esta tienda es PrestaShop 8: puede generar WebP por sí misma. La revisión te dice si está activo y si el tema lo usa."
    : `PrestaShop ${cms.version || ""} no tiene WebP propio: la regla del servidor es la forma limpia.`;
  pintarAtajos();
  modoAjustes();
  const base = (E.actual?.raiz || "").replace(/\/+$/, "");
  const atajo = cms && E.sistema.atajos[cms.cms]?.[0];
  const campo = $("#raiz");
  if (atajo && base && (!campo.value.trim() || campo.value.trim().replace(/\/+$/, "") === base)) campo.value = `${base}/${atajo}`;
  const sinWeb = cms && cms.cms === "desconocido" && E.actual?.tipo !== "local";
  $("#avisoRaiz").classList.toggle("oculto", !sinWeb);
  if (sinWeb) $("#raizActual").textContent = E.actual.raiz || "/";
}

// --- explorador de carpetas y busqueda de la web ------------------------------------
// Tras conectar: si el proyecto no tiene carpeta de la web (o no hay CMS en ella), se busca sola.
async function asistirRaiz() {
  if (!E.cms || E.cms.cms !== "desconocido" || E.actual.tipo === "local" && E.actual.raiz) return;
  try {
    const t = await seguir(await api("/api/buscar_web", { perfil: E.actual.nombre }), "Buscando la web en el servidor");
    if (t.resultados.length === 1) {
      const w = t.resultados[0];
      await fijarRaiz(w.ruta);
      aviso(`${w.nombre} encontrado en ${w.ruta}`);
    } else if (t.resultados.length > 1) {
      await elegirWeb(t.resultados);
    } else {
      aviso("No he encontrado la web sola: elige su carpeta", true);
      const r = await explorar("", "Elegir la carpeta de la web");
      if (r) await fijarRaiz(r);
    }
  } catch (e) { aviso(e.message, true); }
}
async function elegirWeb(webs) {
  const ok = await dialogo("Webs encontradas", `<p>Hay varias webs en este servidor. Elige la de este proyecto:</p>
    ${webs.map((w, i) => `<label class="check"><input type="radio" name="web" value="${esc(w.ruta)}" ${i ? "" : "checked"}>
      <code>${esc(w.ruta)}</code> · ${esc(w.nombre)}</label>`).join("")}`, { si: "Usar esta" });
  if (ok) await fijarRaiz($("#dlgCuerpo input[name=web]:checked").value);
}

function explorar(inicial, titulo = "Elegir carpeta") {
  return new Promise((ok) => {
    const d = $("#dlg");
    $("#dlgTitulo").textContent = titulo;
    $("#dlgSi").textContent = "Elegir esta carpeta"; $("#dlgSi").className = "btn";
    $("#dlgNo").textContent = "Cancelar"; $("#dlgNo").classList.remove("oculto");
    let actual = null;
    const pintar = async (ruta) => {
      $("#dlgCuerpo").innerHTML = `<p class="nota">Cargando...</p>`;
      try {
        const r = await api(`/api/carpetas?perfil=${encodeURIComponent(E.actual.nombre)}&ruta=${encodeURIComponent(ruta || "")}`);
        actual = r.ruta;
        $("#dlgCuerpo").innerHTML = `<p><code>${esc(r.ruta)}</code>${r.cms ? ` <span class="pastilla cms">${esc(r.cms)} aquí</span>` : ""}</p>
          <div class="explorador">${r.padre ? `<button type="button" class="carpeta" data-r="${esc(r.padre)}">↑ Subir</button>` : ""}
          ${r.carpetas.map((c) => `<button type="button" class="carpeta" data-r="${esc(c.ruta)}">📁 ${esc(c.nombre)}</button>`).join("") || `<p class="nota">Sin subcarpetas</p>`}</div>`;
      } catch (e) { $("#dlgCuerpo").innerHTML = `<p class="nota">${esc(e.message)}</p>`; }
    };
    $("#dlgCuerpo").onclick = (ev) => { const b = ev.target.closest("button[data-r]"); if (b) pintar(b.dataset.r); };
    d.onclose = () => { $("#dlgCuerpo").onclick = null; ok(d.returnValue === "si" ? actual : null); };
    d.returnValue = ""; d.showModal(); pintar(inicial);
  });
}

async function fijarRaiz(ruta) {
  const p = { ...E.actual, raiz: ruta }; delete p.conectado;
  await api("/api/perfiles", p);
  E.actual.raiz = ruta;
  $("#raiz").value = "";
  ponerCms(await api(`/api/cms/${encodeURIComponent(E.actual.nombre)}`));
  cargarPerfiles();
  aviso(`Raíz del proyecto: ${ruta}`);
}

$("#btnBuscarWeb").onclick = async () => {
  try {
    const t = await seguir(await api("/api/buscar_web", { perfil: E.actual.nombre }), "Buscando la web en el servidor");
    if (!t.resultados.length) return aviso("No he encontrado ningún CMS. Elige la carpeta a mano.", true);
    await elegirWeb(t.resultados);
  } catch (e) { aviso(e.message, true); }
};
$("#btnExplorarWeb").onclick = async () => {
  const r = await explorar(E.actual.raiz || "", "Elegir la carpeta de la web");
  if (r) await fijarRaiz(r);
};
$("#btnExplorarRaiz").onclick = async () => {
  if (!E.actual?.conectado) return aviso("Conecta primero el proyecto", true);
  const r = await explorar($("#raiz").value.trim() || E.actual.raiz || "", "Elegir la carpeta a revisar");
  if (r) $("#raiz").value = r;
};
function estadoConexion(on) {
  const s = $("#estadoConexion");
  s.textContent = on ? "Conectado" : "Sin conectar"; s.classList.toggle("on", !!on);
}

function pintarAtajos() {
  const raiz = (E.actual.raiz || "").trim();
  const base = raiz.replace(/\/+$/, "");
  const cont = $("#atajos");
  cont.innerHTML = raiz ? "Atajos:" : `<span class="nota">Pon la carpeta raíz en el proyecto para ver atajos.</span>`;
  if (!raiz) return;
  const cms = E.cms?.cms;
  for (const [nombre, rutas] of Object.entries(E.sistema.atajos)) {
    if (cms && cms !== "desconocido" && nombre !== cms) continue;
    for (const r of rutas) {
      const b = document.createElement("button");
      b.textContent = cms && cms !== "desconocido" ? r : `${NOMBRES_CMS[nombre]}: ${r}`;
      b.onclick = () => { $("#raiz").value = `${base}/${r}`; };
      cont.appendChild(b);
    }
  }
}

// --- pestanas ---------------------------------------------------------------------
function pestana(nombre) {
  $$(".pestanas button").forEach((b) => b.classList.toggle("activa", b.dataset.p === nombre));
  $$(".panel").forEach((p) => p.classList.toggle("oculto", p.id !== `p-${nombre}`));
  if (nombre === "lotes") cargarLotes();
  if (nombre === "docs") cargarDocs($("#p-docs"));
}
async function cargarDocs(destino) {
  if (!destino.dataset.cargado) {
    destino.innerHTML = await (await fetch("docs.html")).text();
    destino.dataset.cargado = "1";
  }
}
$("#abrirDocs").onclick = async () => {
  $("#vacio").classList.add("oculto"); $("#trabajo").classList.add("oculto");
  $("#docsSueltos").classList.remove("oculto");
  await cargarDocs($("#docsSueltosCuerpo"));
};
$("#cerrarDocs").onclick = () => {
  $("#docsSueltos").classList.add("oculto");
  (E.actual ? $("#trabajo") : $("#vacio")).classList.remove("oculto");
};
$$(".pestanas button").forEach((b) => (b.onclick = () => pestana(b.dataset.p)));

// --- listado ----------------------------------------------------------------------
function resetListado() {
  E.listado = []; E.seleccion.clear(); E.limite = POR_PAGINA;
  $("#zonaListado").classList.add("oculto");
}

$("#btnListar").onclick = async () => {
  const raiz = $("#raiz").value.trim();
  if (!raiz) return aviso("Indica la carpeta a revisar", true);
  try {
    const t = await seguir(await api("/api/listar", { perfil: E.actual.nombre, raiz }), "Listando imágenes");
    E.listado = t.resultados; E.raizListado = raiz; E.seleccion.clear(); E.limite = POR_PAGINA;
    pintarFormatos();
    $("#zonaListado").classList.remove("oculto");
    pintarListado();
  } catch (e) { aviso(e.message, true); }
};

function filtradas() {
  const txt = $("#fTexto").value.trim().toLowerCase();
  const min = Number($("#fMin").value || 0) * 1024;
  const fmts = $$("#fFormatos input:checked").map((c) => c.value);
  const sinMini = $("#fExcluirMini").checked;
  const orden = $("#fOrden").value, campo = orden.slice(0, -1), sentido = orden.endsWith("-") ? -1 : 1;
  const valor = { peso: (x) => x.tamano, fecha: (x) => x.mtime, ruta: (x) => x.ruta.toLowerCase() }[campo];
  return E.listado.filter((x) =>
    x.tamano >= min && fmts.includes(x.formato) &&
    (!txt || x.ruta.toLowerCase().includes(txt)) && (!sinMini || !MINIATURA_PS.test(x.ruta)))
    .sort((a, b) => (valor(a) > valor(b) ? 1 : valor(a) < valor(b) ? -1 : 0) * sentido);
}

// Casillas de formato con cuantas hay de cada uno. Se conserva lo que estaba marcado.
function pintarFormatos() {
  const antes = new Set($$("#fFormatos input").filter((c) => !c.checked).map((c) => c.value));
  const cuenta = {};
  E.listado.forEach((x) => (cuenta[x.formato] = (cuenta[x.formato] || 0) + 1));
  const orden = ["jpg", "png", "webp", "gif", "avif", "svg"];
  const fmts = Object.keys(cuenta).sort((a, b) => ((orden.indexOf(a) + 99) % 99) - ((orden.indexOf(b) + 99) % 99));
  $("#fFormatos").innerHTML = fmts.map((f) => `<label class="check"><input type="checkbox" value="${esc(f)}" ${antes.has(f) ? "" : "checked"}>
    ${esc(f.toUpperCase())} <small>${cuenta[f].toLocaleString("es-ES")}</small></label>`).join("");
}

function pintarListado() {
  const total = E.listado.reduce((s, x) => s + x.tamano, 0);
  const f = filtradas();
  const pesoF = f.reduce((s, x) => s + x.tamano, 0);
  const grandes = E.listado.filter((x) => x.tamano > 200 * 1024).length;
  $("#cifrasListado").innerHTML = `
    <div class="cifra"><div class="v">${E.listado.length.toLocaleString("es-ES")}</div><div class="e">imágenes en total</div></div>
    <div class="cifra"><div class="v">${peso(total)}</div><div class="e">peso total</div></div>
    <div class="cifra destacada"><div class="v">${grandes.toLocaleString("es-ES")}</div><div class="e">pesan más de 200 kB</div></div>
    <div class="cifra"><div class="v">${f.length.toLocaleString("es-ES")}</div><div class="e">con estos filtros · ${peso(pesoF)}</div></div>`;
  const [campoO, sentidoO] = [$("#fOrden").value.slice(0, -1), $("#fOrden").value.slice(-1)];
  $$("#tablaListado th.ordenable").forEach((th) => (th.dataset.flecha = th.dataset.o === campoO ? (sentidoO === "-" ? " ↓" : " ↑") : ""));
  const tb = $("#tablaListado tbody");
  tb.innerHTML = f.slice(0, E.limite).map((x) => `<tr>
    <td><input type="checkbox" data-r="${esc(x.ruta)}" ${E.seleccion.has(x.ruta) ? "checked" : ""}></td>
    <td class="ruta">${rutaHtml(x.ruta)}</td><td class="num">${peso(x.tamano)}</td>
    <td>${esc(x.formato)}</td><td>${fecha(x.mtime)}</td></tr>`).join("") ||
    `<tr><td colspan="5" class="nota">Ninguna imagen cumple los filtros.</td></tr>`;
  $("#masListado").classList.toggle("oculto", f.length <= E.limite);
  $("#masListado").textContent = `Mostrar más (${(f.length - E.limite).toLocaleString("es-ES")} restantes)`;
  infoSeleccion();
}
function infoSeleccion() {
  const sel = E.listado.filter((x) => E.seleccion.has(x.ruta));
  $("#selInfo").textContent = `${sel.length.toLocaleString("es-ES")} seleccionadas · ${peso(sel.reduce((s, x) => s + x.tamano, 0))}`;
  $("#btnSimular").disabled = !sel.length;
}
$("#tablaListado").onchange = (ev) => {
  const r = ev.target.dataset.r; if (!r) return;
  ev.target.checked ? E.seleccion.add(r) : E.seleccion.delete(r);
  infoSeleccion();
};
["#fTexto", "#fMin", "#fFormatos", "#fExcluirMini", "#fOrden"].forEach((s) => ($(s).oninput = () => { E.limite = POR_PAGINA; pintarListado(); }));
// Pulsar la cabecera ordena por esa columna; pulsarla otra vez invierte el orden.
$$("#tablaListado th.ordenable").forEach((th) => (th.onclick = () => {
  const o = $("#fOrden"), campo = th.dataset.o;
  const inicial = campo === "ruta" ? "+" : "-";
  o.value = o.value.startsWith(campo) ? campo + (o.value.endsWith("-") ? "+" : "-") : campo + inicial;
  E.limite = POR_PAGINA; pintarListado();
}));
$("#masListado").onclick = () => { E.limite += POR_PAGINA; pintarListado(); };
$("#selTodo").onclick = () => { filtradas().forEach((x) => E.seleccion.add(x.ruta)); pintarListado(); };
$("#selNada").onclick = () => { E.seleccion.clear(); pintarListado(); };
$("#aCalidad").oninput = (e) => ($("#vCalidad").textContent = e.target.value);
function modoAjustes() {
  const modo = $("#aModo").value, cambia = CAMBIAN_WEB.includes(modo);
  $$(".no-wp").forEach((e) => e.classList.toggle("oculto", cambia));
  $$(".solo-cambio").forEach((e) => e.classList.toggle("oculto", !cambia));
  $("#explicaModo").innerHTML = explicacion(modo);
}
$("#aModo").onchange = modoAjustes;

function ajustes() {
  return {
    modo: $("#aModo").value, calidad: Number($("#aCalidad").value),
    ancho_max: Number($("#aAncho").value || 0), alto_max: Number($("#aAlto").value || 0),
    quitar_metadatos: $("#aMeta").checked, progresivo: $("#aProg").checked,
    png_perdida: $("#aPngPerdida").checked,
  };
}

$("#btnSimular").onclick = async () => {
  const elementos = E.listado.filter((x) => E.seleccion.has(x.ruta)).map(({ ruta, tamano, mtime }) => ({ ruta, tamano, mtime }));
  if (["wordpress", "contenido"].includes($("#aModo").value) && !E.actual.url) {
    return aviso("Para convertir y cambiar la web, pon la URL de la web en el proyecto (botón ✎)", true);
  }
  if (elementos.length > 2000) {
    const ok = await dialogo("Muchas imágenes", `<p>Vas a simular ${elementos.length.toLocaleString("es-ES")} imágenes. Se descargan todas a tu equipo y puede tardar. ¿Seguimos?</p>`, { si: "Simular" });
    if (!ok) return;
  }
  try {
    const t = await seguir(await api("/api/simular", { perfil: E.actual.nombre, raiz: E.raizListado, elementos, ajustes: ajustes() }),
      "Simulando (no se sube nada)");
    E.sim = t;
    E.simSel = new Set(t.resultados.filter((r) => r.estado === "mejora").map((r) => r.ruta));
    pintarSim();
    pestana("simulacion");
  } catch (e) { aviso(e.message, true); }
};

// --- simulacion -------------------------------------------------------------------
function resetSim() {
  E.sim = null; E.simSel.clear();
  $("#zonaSim").classList.add("oculto"); $("#simVacia").classList.remove("oculto");
}

const ETIQUETAS = { mejora: "Mejora", sin_mejora: "Sin mejora", no_soportada: "No aplica", error: "Error",
  aplicada: "Aplicada", restaurada: "Restaurada" };

function pintarSim() {
  const s = E.sim, rs = s.resultados;
  $("#simVacia").classList.add("oculto"); $("#zonaSim").classList.remove("oculto");
  const mej = rs.filter((r) => r.estado === "mejora" || r.estado === "aplicada");
  const antes = mej.reduce((a, r) => a + r.antes, 0), despues = mej.reduce((a, r) => a + r.despues, 0);
  const webp = s.extra.ajustes?.modo === "webp";
  const modoWp = s.extra.modo === "wordpress";
  const cambiaWeb = CAMBIAN_WEB.includes(s.extra.modo);
  const refs = s.extra.referencias || {};
  const infoWeb = modoWp ? `WordPress ${esc(s.extra.wordpress?.wordpress || "")}${s.extra.wordpress?.plugins?.length ? " · " + esc(s.extra.wordpress.plugins.filter((p) => /elementor|woocommerce|rocket|litespeed|cache|yoast|seo|rank/i.test(p)).join(", ")) : ""}`
    : s.extra.modo === "contenido" ? `${esc(NOMBRES_CMS[s.extra.cms] || "")} ${esc(s.extra.deteccion?.version || "")} · PHP ${esc(s.extra.estado_web?.php || "")} · ${esc(s.extra.estado_web?.tablas || "")} tablas revisadas`
    : s.extra.modo === "estatica" ? `${(s.extra.textos || []).length} archivos de texto con referencias` : "";
  const totalRefs = Object.values(refs).reduce((a, n) => a + n, 0);
  $("#cifrasSim").innerHTML = `
    <div class="cifra"><div class="v">${rs.length}</div><div class="e">simuladas</div></div>
    <div class="cifra"><div class="v">${mej.length}</div><div class="e">mejoran</div></div>
    <div class="cifra destacada"><div class="v">${peso(antes - despues)}</div><div class="e">${webp ? "menos en las versiones WebP" : "de ahorro"}${antes ? " · " + pct(1 - despues / antes) : ""}</div></div>
    <div class="cifra"><div class="v">${peso(antes)} → ${peso(despues)}</div><div class="e">peso de las que mejoran${modoWp ? " (con todos sus tamaños)" : ""}</div></div>
    ${cambiaWeb ? `<div class="cifra"><div class="v">${totalRefs}</div><div class="e">referencias que cambiarán en ${(s.extra.paginas || []).length} páginas</div></div>
    <div class="tarjeta" style="grid-column:1/-1;margin:0">
      <b>Dónde se cambia${s.extra.modo === "estatica" ? " (archivos)" : " (tabla.columna)"}:</b> ${Object.entries(refs).map(([k, n]) => `<code>${esc(k)}</code> ${n}`).join(" · ") || "ninguna referencia"}
      ${(s.extra.paginas || []).length ? `<details><summary>Páginas afectadas</summary><ul>${s.extra.paginas.map((p) => `<li><a href="${esc(p.url)}" target="_blank" rel="noopener">${esc(p.titulo || p.url)}</a> <small>${esc(p.tipo || "")}</small></li>`).join("")}</ul></details>` : ""}
      ${(s.extra.problemas || []).length ? `<p class="nota">⚠ ${s.extra.problemas.length} sitios no se pueden cambiar de forma segura y se quedan como están (${esc(s.extra.problemas[0].t)}: ${esc(s.extra.problemas[0].motivo)}).</p>` : ""}
      <p class="nota">${infoWeb}</p>
    </div>` : ""}`;
  const q = (r, cual) => `/api/vista?simulacion=${s.id}&ruta=${encodeURIComponent(r.ruta)}&cual=${cual}`;
  $("#tablaSim tbody").innerHTML = rs.map((r, i) => {
    const puede = r.estado === "mejora";
    const medidas = modoWp && r.archivos ? `${r.archivos.length} tamaños${r.referencias != null ? ` · <b>${r.referencias}</b> ref.` : ""}`
      : cambiaWeb && r.referencias ? `${r.ancho}×${r.alto} · <b>${r.referencias}</b> ref.` : r.ancho ? `${r.ancho}×${r.alto}${r.ancho_nuevo && (r.ancho_nuevo !== r.ancho || r.alto_nuevo !== r.alto) ? ` → <b>${r.ancho_nuevo}×${r.alto_nuevo}</b>` : ""}` : "–";
    return `<tr>
      <td><input type="checkbox" data-r="${esc(r.ruta)}" ${E.simSel.has(r.ruta) ? "checked" : ""} ${puede ? "" : "disabled"}></td>
      <td>${r.despues ? `<img class="miniatura" loading="lazy" src="${q(r, "optimizada")}" data-i="${i}" alt="">` : ""}</td>
      <td class="ruta">${rutaHtml(r.ruta)}${modoWp && r.id ? `<span class="motivo">Biblioteca #${r.id} → .webp</span>` : ""}${(webp || (cambiaWeb && !modoWp)) && r.destino && r.destino !== r.ruta ? `<span class="motivo">→ ${esc(r.destino.split("/").pop())}</span>` : ""}</td>
      <td class="num">${peso(r.antes)}</td><td class="num">${peso(r.despues)}</td>
      <td class="num ${r.ahorro > 0.3 ? "ahorro-alto" : ""}">${r.ahorro != null ? pct(r.ahorro) : "–"}</td>
      <td>${medidas}</td>
      <td><span class="est ${r.estado}">${ETIQUETAS[r.estado] || r.estado}</span>${r.motivo ? `<span class="motivo">${esc(r.motivo)}</span>` : ""}</td></tr>`;
  }).join("");
  infoSimSel();
}
function infoSimSel() {
  const sel = E.sim.resultados.filter((r) => E.simSel.has(r.ruta));
  const ahorro = sel.reduce((a, r) => a + r.antes - r.despues, 0);
  $("#simSelInfo").textContent = `${sel.length} marcadas · ${peso(ahorro)} menos`;
  $("#btnAplicar").disabled = !sel.length;
}
$("#tablaSim").onchange = (ev) => {
  const r = ev.target.dataset.r; if (!r) return;
  ev.target.checked ? E.simSel.add(r) : E.simSel.delete(r);
  infoSimSel();
};
$("#simTodo").onclick = () => { E.sim.resultados.filter((r) => r.estado === "mejora").forEach((r) => E.simSel.add(r.ruta)); pintarSim(); };

$("#tablaSim").onclick = (ev) => {
  const img = ev.target.closest("img[data-i]"); if (!img) return;
  const r = E.sim.resultados[Number(img.dataset.i)];
  const q = (cual) => `/api/vista?simulacion=${E.sim.id}&ruta=${encodeURIComponent(r.ruta)}&cual=${cual}`;
  $("#cmpTitulo").textContent = relativa(r.ruta);
  $("#cmpAntes").src = q("original"); $("#cmpDespues").src = q("optimizada");
  $("#cmpInfo").textContent = `Original ${peso(r.antes)} (${r.ancho}×${r.alto}) · Optimizada ${peso(r.despues)} (${r.ancho_nuevo}×${r.alto_nuevo}) · Ahorro ${pct(r.ahorro)}. Arrastra para comparar.`;
  $("#cmpSlider").value = 50; moverComparador();
  $("#comparar").showModal();
};
function moverComparador() {
  const v = $("#cmpSlider").value;
  $("#cmpCapa").style.clipPath = `inset(0 0 0 ${v}%)`;
  $("#comparador").style.setProperty("--pos", `${v}%`);
}
$("#cmpSlider").oninput = moverComparador;

$("#btnAplicar").onclick = async () => {
  const rutas = [...E.simSel];
  const sel = E.sim.resultados.filter((r) => E.simSel.has(r.ruta));
  const ahorro = sel.reduce((a, r) => a + r.antes - r.despues, 0);
  const webp = E.sim.extra.ajustes?.modo === "webp";
  if (CAMBIAN_WEB.includes(E.sim.extra.modo)) return aplicarCambio(rutas, sel);
  const ok = await dialogo("Aplicar en el servidor", `
    <p>Se van a ${webp ? "crear" : "reemplazar"} <b>${rutas.length} imágenes</b> en <b>${esc(E.actual.nombre)}</b>${webp ? " (versiones .webp junto a los originales, que no se tocan)" : ` (${peso(ahorro)} menos)`}.</p>
    <ul>
      <li>Antes de cada cambio se guarda copia del original en tu equipo.</li>
      <li>Si una imagen ha cambiado en el servidor desde la simulación, se salta.</li>
      <li>Todo queda en el historial y se puede restaurar.</li>
    </ul>
    <p class="nota">Si la web usa CDN o caché de imágenes, puede tardar en verse el cambio.${webp ? " Para que la web sirva los .webp hace falta que el CMS o el servidor los use." : ""}</p>`,
    { si: `Aplicar ${rutas.length}` });
  if (!ok) return;
  try {
    const t = await seguir(await api("/api/aplicar", { perfil: E.actual.nombre, simulacion: E.sim.id, rutas }), "Aplicando en el servidor");
    const porRuta = Object.fromEntries(t.resultados.map((r) => [r.ruta, r]));
    E.sim.resultados.forEach((r) => {
      const a = porRuta[r.ruta]; if (!a) return;
      if (a.estado === "aplicada") { r.estado = "aplicada"; r.motivo = `Lote ${t.extra.lote}`; E.simSel.delete(r.ruta); }
      else { r.estado = "error"; r.motivo = a.motivo; E.simSel.delete(r.ruta); }
    });
    pintarSim();
    const errores = t.resultados.filter((r) => r.estado === "error").length;
    aviso(`${t.extra.aplicadas} aplicadas${errores ? ` · ${errores} con error (mira la tabla)` : ""}`, !!errores);
  } catch (e) { aviso(e.message, true); }
};

async function aplicarCambio(rutas, sel) {
  const refs = Object.values(E.sim.extra.referencias || {}).reduce((a, n) => a + n, 0);
  const retirar = $("#aRetirar").checked;
  const modo = E.sim.extra.modo;
  const pasos = {
    wordpress: [
      "Copia de los originales en tu equipo.", "Se suben los .webp junto a los originales.",
      "Se comprueba en vivo que el servidor entrega los .webp. Si no, se para aquí y no se toca nada más.",
      "Se sube el ayudante temporal a <code>wp-content/mu-plugins/</code>.",
      "Cada imagen de la biblioteca pasa a apuntar a su WebP (mismo número).",
      "Se cambian las referencias. La copia de cada fila se guarda en tu equipo.",
      "Se vacían las cachés y se comprueban las páginas en vivo."],
    contenido: [
      "Copia de los originales en tu equipo.", "Se suben los .webp junto a los originales.",
      "Se comprueba en vivo que el servidor entrega los .webp. Si un .htaccess lo impide, se añade webp a su lista (con copia). Si aun así no, se para aquí.",
      "Se sube el ayudante temporal a la raíz de la web.",
      "Se cambian las rutas en la base de datos. La copia de cada fila se guarda en tu equipo.",
      "Se vacían las cachés del CMS y se comprueban las páginas en vivo."],
    estatica: [
      "Copia de los originales y de cada archivo de texto en tu equipo.", "Se suben los .webp junto a los originales.",
      "Se comprueba en vivo que el servidor entrega los .webp. Si no, se para aquí.",
      "Se suben los .html, .css y .js con las rutas cambiadas.", "Se comprueban las páginas en vivo."],
  }[modo];
  pasos.push(retirar ? "Si todo va bien, se retiran los archivos antiguos." : "Los archivos antiguos se conservan.");
  if (modo !== "estatica") pasos.push("Se borra el ayudante.");
  const ok = await dialogo("Convertir y cambiar la web", `
    <p>Se van a convertir <b>${rutas.length} imágenes</b> de <b>${esc(E.actual.nombre)}</b> a WebP${modo === "wordpress" ? " (con todos sus tamaños)" : ""}
      y a cambiar hasta <b>${refs} referencias</b> en la web.</p>
    <ol>${pasos.map((p) => `<li>${p}</li>`).join("")}</ol>
    <p class="nota">Todo se puede restaurar desde el historial. Si la web tiene CDN, puede tardar en verse.</p>`,
    { si: `Convertir ${rutas.length}` });
  if (!ok) return;
  try {
    const t = await seguir(await api("/api/aplicar", { perfil: E.actual.nombre, simulacion: E.sim.id, rutas, retirar_antiguos: retirar }),
      "Convirtiendo y cambiando la web");
    const porRuta = Object.fromEntries(t.resultados.map((r) => [r.ruta, r]));
    E.sim.resultados.forEach((r) => {
      const a = porRuta[r.ruta]; if (!a) return;
      E.simSel.delete(r.ruta);
      if (a.estado === "aplicada") { r.estado = "aplicada"; r.motivo = `Lote ${t.extra.lote}`; }
      else { r.estado = "error"; r.motivo = a.motivo; }
    });
    pintarSim();
    const malas = (t.extra.verificacion || []).filter((v) => !v.ok);
    await dialogo("Resultado", `<p><b>${t.extra.aplicadas}</b> imágenes convertidas y <b>${t.extra.referencias}</b> referencias cambiadas.</p>
      <p>Verificación en vivo: ${malas.length ? `<b style="color:var(--rojo)">${malas.length} páginas con restos</b>` : `<b style="color:#0b6b22">todas las páginas usan ya el WebP</b>`}
      (${(t.extra.verificacion || []).length} revisadas).</p>
      ${malas.length ? `<ul>${malas.map((m) => `<li>${esc(m.url)}: ${esc((m.quedan || []).join(", ") || m.error || "")}</li>`).join("")}</ul>` : ""}
      ${t.extra.aviso ? `<p class="nota">${esc(t.extra.aviso)}</p>` : ""}`, { si: "Entendido", no: "" });
  } catch (e) { aviso(e.message, true); }
}

// --- diagnostico de permisos ---------------------------------------------------------
$("#btnDiag").onclick = async () => {
  try {
    const r = await api("/api/diagnostico", { perfil: E.actual.nombre });
    await dialogo("Diagnóstico de permisos", `<table class="tabla"><thead><tr><th>Carpeta</th><th>Permisos y dueño</th><th>Escritura</th></tr></thead><tbody>
      ${r.carpetas.map((c) => `<tr><td class="ruta">${esc(c.carpeta)}</td><td><code>${esc(c.detalle || (c.existe ? "?" : "no existe"))}</code></td>
        <td>${c.existe ? (c.escribible ? "✓ se puede" : `✗ no se puede<span class="motivo">${esc(c.error)}</span>`) : "–"}</td></tr>`).join("")}
      </tbody></table>
      <p class="nota">Si una carpeta no admite escritura, suele ser porque es del usuario del servidor web y no del de FTP/SFTP.
      El técnico del hosting puede dar permiso al usuario de FTP (ver Documentación).</p>`, { si: "Entendido", no: "" });
  } catch (e) { aviso(e.message, true); }
};

// --- regla del catalogo (PrestaShop) ------------------------------------------------
$("#btnRegla").onclick = async () => {
  try {
    const t = await seguir(await api("/api/regla/simular", { perfil: E.actual.nombre }), "Revisando (no se cambia nada)");
    const x = t.extra;
    const puede = x.copias_webp > 0 && !x.ya_activa;
    const nativo = x.webp_nativo ? `<li>WebP propio de PrestaShop 8: <b>${x.webp_nativo_activo ? "activo" : "no activo"}</b>
        (formatos: ${esc(x.formatos || "jpg")}). Tema <code>${esc(x.tema || "")}</code>: ${x.tema_usa_webp === true ? "usa WebP" : x.tema_usa_webp === false ? "no usa WebP" : "no se pudo comprobar"}.</li>` : "";
    const ok = await dialogo("Regla del servidor para el catálogo", `
      <ul>
        <li>Servidor: <b>${esc(x.servidor || "desconocido")}</b> · portada ${esc(x.portada)}</li>
        <li>Copias WebP en el catálogo: <b>${x.copias_webp}</b>${x.copias_webp >= 400 ? " o más" : ""}</li>
        <li>La regla ${x.ya_activa ? "<b>ya está activa</b>" : "no está activa"}. ${x.existe ? "" : "No hay .htaccess: se crearía."}</li>
        ${nativo}
      </ul>
      ${(x.avisos || []).map((a) => `<p class="nota">⚠ ${esc(a)}</p>`).join("")}
      <details><summary>Bloque que se añade ${esc(x.posicion)}</summary><pre class="codigo">${esc(x.bloque)}</pre></details>
      ${puede ? `<p>Al activarla: copia del .htaccess en tu equipo, se añade el bloque y se comprueba en vivo que la portada carga y que
        una foto llega en WebP solo a quien lo acepta. Si algo falla, el .htaccess vuelve a como estaba.</p>` : ""}`,
      { si: puede ? "Activar la regla" : "Cerrar", no: puede ? "Cancelar" : "" });
    if (!ok || !puede) return;
    const a = await seguir(await api("/api/regla/activar", { perfil: E.actual.nombre }), "Activando la regla");
    await dialogo(a.extra.deshecho ? "No se ha activado" : "Regla activada", `
      ${a.extra.aviso ? `<p>${esc(a.extra.aviso)}</p>` : "<p>La regla está activa y comprobada en vivo.</p>"}
      <ul>${(a.extra.verificacion || []).map((v) => `<li>${v.ok ? "✓" : "✗"} ${esc(v.url)} <small>${esc(v.detalle || `${v.estado} ${v.tipo}`)}</small></li>`).join("")}</ul>
      <p class="nota">Se puede quitar desde el historial.</p>`, { si: "Entendido", no: "" });
    cargarLotes();
  } catch (e) { aviso(e.message, true); }
};

// --- lotes -------------------------------------------------------------------------
async function cargarLotes() {
  if (!E.actual) return;
  const lista = await api(`/api/lotes/${encodeURIComponent(E.actual.nombre)}`);
  const cont = $("#listaLotes");
  if (!lista.length) { cont.innerHTML = `<div class="tarjeta nota">Todavía no se ha aplicado nada en este proyecto.</div>`; return; }
  cont.innerHTML = lista.map((l) => {
    const vivos = l.aplicadas - l.restauradas;
    const filas = l.archivos.map((a) => `<tr>
      <td class="ruta">${esc(a.destino)}</td><td class="num">${peso(a.antes)}</td><td class="num">${peso(a.despues)}</td>
      <td><span class="est ${a.restaurada ? "restaurada" : a.estado}">${a.restaurada ? "Restaurada" : ETIQUETAS[a.estado] || a.estado}</span>${a.motivo ? `<span class="motivo">${esc(a.motivo)}</span>` : ""}</td>
      <td>${!["wordpress", "contenido", "estatica", "regla"].includes(l.modo) && a.estado === "aplicada" && !a.restaurada ? `<button class="btn sec peq" data-lote="${esc(l.lote)}" data-ruta="${esc(a.ruta)}">Restaurar</button>` : ""}</td></tr>`).join("");
    return `<div class="tarjeta lote">
      <div class="lote-cab">
        <div><h3 style="margin:0">${new Date(l.fecha).toLocaleString("es-ES")}</h3>
          <div class="datos">Lote ${esc(l.lote)} · ${{
            wordpress: `convertidas en WordPress (${l.referencias} referencias)`,
            contenido: `convertidas en ${esc(NOMBRES_CMS[l.cms] || "el CMS")} (${l.referencias} referencias)`,
            estatica: `convertidas en la web estática (${l.referencias} referencias)`,
            regla: "regla del servidor para el catálogo", webp: "WebP creados" }[l.modo] || "recomprimidas"}: ${l.aplicadas}${l.restauradas ? ` · restauradas: ${l.restauradas}` : ""}${l.ahorro ? ` · ahorro vigente ${peso(l.ahorro)}` : ""}</div></div>
        ${vivos > 0 ? `<button class="btn peligro peq" data-lote="${esc(l.lote)}">${l.modo === "regla" ? "Quitar la regla" : `Restaurar lote (${vivos})`}</button>` : ""}
      </div>
      <details><summary>Ver imágenes</summary><div class="tabla-wrap" style="margin-top:8px"><table class="tabla">
        <thead><tr><th>Imagen</th><th class="num">Antes</th><th class="num">Después</th><th>Estado</th><th></th></tr></thead>
        <tbody>${filas}</tbody></table></div></details></div>`;
  }).join("");
}

$("#listaLotes").onclick = async (ev) => {
  const b = ev.target.closest("button[data-lote]"); if (!b) return;
  const lote = b.dataset.lote, ruta = b.dataset.ruta;
  const ok = await dialogo(ruta ? "Restaurar imagen" : "Restaurar lote",
    `<p>${ruta ? `Se devuelve el original de <code>${esc(ruta)}</code>` : `Se devuelven al servidor los originales del lote <b>${esc(lote)}</b>`}.
     Las imágenes que alguien haya cambiado después no se tocan.</p>`, { si: "Restaurar", peligro: true });
  if (!ok) return;
  try {
    const t = await seguir(await api("/api/restaurar", { perfil: E.actual.nombre, lote, rutas: ruta ? [ruta] : null }), "Restaurando");
    const err = t.resultados.filter((r) => r.estado === "error");
    aviso(t.mensaje + (err.length ? ` · ${err.length} sin restaurar: ${err[0].motivo}` : ""), !!err.length);
    cargarLotes();
  } catch (e) { aviso(e.message, true); }
};

// --- arranque ------------------------------------------------------------------------
(async () => {
  try { await cargarSistema(); await cargarPerfiles(); }
  catch (e) { aviso("No se puede hablar con el servidor local: " + e.message, true); }
})();
