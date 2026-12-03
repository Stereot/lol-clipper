// Conversa com o servidor do painel (lol_clipper/painel.py).

export async function api(path, { method = "GET", body } = {}) {
  const res = await fetch(path, {
    method,
    headers: body !== undefined ? { "Content-Type": "application/json" } : {},
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.erro || `Erro ${res.status}`);
  return data;
}

// Envia um arquivo grande direto para a pasta de gravações, com progresso.
export function upload(file, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const params = new URLSearchParams({ nome: file.name, modificado: String(file.lastModified / 1000) });
    xhr.open("PUT", `/api/gravacoes/enviar?${params}`);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onload = () => {
      const data = JSON.parse(xhr.responseText || "{}");
      xhr.status < 300 ? resolve(data) : reject(new Error(data.erro || `Erro ${xhr.status}`));
    };
    xhr.onerror = () => reject(new Error("Falha na conexão com o painel"));
    xhr.send(file);
  });
}

// Tarefas (cortar, renderizar): consulta o servidor com mais frequência enquanto algo roda.
export const tasks = {
  list: [],
  listeners: new Set(),
  on(fn) { this.listeners.add(fn); fn(this.list); return () => this.listeners.delete(fn); },
  running() { return this.list.some((t) => t.status === "rodando" || t.status === "fila"); },
  async refresh() {
    try { this.list = await api("/api/tarefas"); } catch { return; }
    this.loaded = true;
    this.listeners.forEach((fn) => fn(this.list));
  },
  // Resolve quando a tarefa termina (ok ou erro).
  wait(id) {
    return new Promise((resolve) => {
      const off = this.on((list) => {
        const t = list.find((x) => x.id === id);
        if (t && (t.status === "ok" || t.status === "erro")) { off(); resolve(t); }
      });
    });
  },
};

(async function poll() {
  await tasks.refresh();
  setTimeout(poll, tasks.running() ? 1000 : 4000);
})();

export function kick() { tasks.refresh(); }
