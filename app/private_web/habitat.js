(() => {
  const root = document.querySelector("#habitat");
  if (!root) return;
  const $ = (id) => document.getElementById(id);
  const owner = root.dataset.mode === "owner";
  const editor = root.querySelector("textarea");
  const account = root.dataset.account;
  let selected = null,
    pending = null,
    generation = 0,
    timer,
    stopped,
    sending = false;
  const put = (parent, tag, text, cls = "") => {
    const node = document.createElement(tag);
    node.className = cls;
    node.textContent = text;
    parent.append(node);
    return node;
  };
  const labels = {
    target_unavailable: "Не удалось подтвердить адресата",
    recorded: "Сохранено",
    confirmed: "Отправка подтверждена",
    prepared: "Подготовлено к отправке",
    read: "Прочитано",
    unavailable: "Источник недоступен",
    queued: "В очереди",
    yielded: "Материалы сохранены. Жду очереди.",
    cancelled: "Исследование отменено",
    plan: "Новый план",
    cancel_plan: "План снят",
    comment_on: "Ответ на запись",
    continue_read: "Продолжение исследования",
    page: "Страница",
    feed: "Лента",
    running: "Готовится ответ",
    unknown: "Результат не подтверждён. Повтор может создать второй запрос.",
    no_action: "Без публикации",
    discover: "Случайная выборка",
    watch: "Наблюдение",
    watch_wake: "Наблюдение с пробуждением",
    unwatch: "Наблюдение снято",
    archive: "В архив",
    restore: "Из архива",
    recall: "Поиск в памяти",
    threads_post: "Чтение поста",
    budget_blocked: "Недостаточно бюджета",
    operation_limit: "Достигнут предел вызовов",
    stopped: "Работа остановлена",
    timeout: "Истекло время ожидания",
    invalid_output: "Ответ не прошёл проверку",
    context_full: "Обязательная история не поместилась",
    decided: "Решение сохранено",
    failed: "Ошибка обработки",
    research: "Исследование",
    draft: "Черновик",
    publish: "Пост",
    respond: "Ответ",
    threads_top: "Популярное по запросу в Threads",
    threads_next: "Следующая страница Threads",
    threads_search: "Поиск в Threads",
    threads_conversation: "Обсуждение в Threads",
    threads_profile: "Профиль Threads",
    x_search: "Поиск в X",
    reply: "Ответ",
  };
  const date = (value) =>
    value ? new Date(value).toLocaleString("ru-RU") : "—";
  function invalidate() {
    generation++;
    clearTimeout(timer);
    root.replaceChildren();
    location.replace("/login");
  }
  async function request(url, data) {
    const response = await fetch(url, {
      method: data ? "POST" : "GET",
      cache: "no-store",
      credentials: "same-origin",
      headers: {
        "X-Chat-Account": account,
        "X-CSRF-Token": root.dataset.csrf,
        "Content-Type": "application/json",
      },
      body: data ? JSON.stringify(data) : undefined,
      signal: AbortSignal.timeout(12000),
    });
    if ([401, 403, 409].includes(response.status)) invalidate();
    if (!response.ok) throw new Error("unavailable");
    return response.json();
  }
  const icons = {
    refresh: "M20 5v6h-6M4 19v-6h6M20 11a8 8 0 0 0-15-3m-1 5a8 8 0 0 0 15 3",
    x: "M6 6l12 12M6 18L18 6",
    chat: "M20 11.5a8.6 8.6 0 0 1-12 8L3 21l1.5-5A8.6 8.6 0 1 1 20 11.5Z",
    mark: "M6 4Q6 3 7 3H17Q18 3 18 4V21L12 17L6 21Z",
    search: "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6",
    gear: "M10 2h4l.7 2.5 2 .9 2.4-1.1 2.1 3.5-2 2 .2 3.3 2 2-2.1 3.7-2.5-1-2 .9L14 22h-4l-.7-3-2-.9-2.5 1-2-3.6 2-2v-3L2.7 8.3l2-3.6 2.5 1 2-.9Z M15.5 12a3.5 3.5 0 1 0-7 0 3.5 3.5 0 1 0 7 0",
    menu: "M3 6h18M3 12h18M3 18h18",
    moon: "M20.7 14A9 9 0 0 1 10 3.3 9 9 0 1 0 20.7 14Z",
    sun: "M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1",
    control:
      "M3 7h3m6 0h9M3 17h9m6 0h3M12 7a3 3 0 1 0-6 0 3 3 0 1 0 6 0M18 17a3 3 0 1 0-6 0 3 3 0 1 0 6 0",
    up: "M12 20V4m-7 7 7-7 7 7",
    lock: "M6 10V8a6 6 0 0 1 12 0v2M5 10h14v11H5Z M12 14v3",
    link: "M9 15l6-6m-2-3 2-2a4 4 0 0 1 6 6l-3 3M6 11l-3 3a4 4 0 0 0 6 6l2-2",
    chev: "M9 6l6 6-6 6",
    pencil: "M4 16L17 3l4 4L8 20l-5 1ZM14 6l4 4",
    arrow: "M3 12h17m-6-6 6 6-6 6",
    tick: "M4 13l5 5L20 6",
  };
  function icon(name) {
    return name === "logo"
      ? '<svg aria-hidden="true" class="logo" viewBox="0 0 42 42">' +
          Array.from(
            { length: 13 },
            (_, i) =>
              '<ellipse cx="21" cy="21" rx="8" ry="19" transform="rotate(' +
              (i * 180) / 13 +
              ' 21 21)"/>',
          ).join("") +
          "</svg>"
      : '<svg aria-hidden="true" viewBox="0 0 24 24"><path d="' +
          icons[name] +
          '"/></svg>';
  }
  document
    .querySelectorAll("[data-icon]")
    .forEach((e) => e.insertAdjacentHTML("afterbegin", icon(e.dataset.icon)));
  function art(index) {
    let a =
      '<svg class="art" viewBox="0 0 360 218" preserveAspectRatio="xMidYMid slice" aria-hidden="true">';
    a +=
      '<g opacity=".18" stroke-width=".75" stroke-dasharray="2 5"><path d="M22 109H360M177 0V218M91 0V218M263 0V218M22 36H360M22 182H360"/></g>';
    for (let j = 0; j < 39; j++) {
      let t = j / 38,
        angle = -36 + index * 38,
        rx = 126 - t * 63,
        ry = 45 + t * 41;
      a +=
        '<ellipse cx="' +
        (193 + 16 * Math.sin(t * 5)) +
        '" cy="109" rx="' +
        rx +
        '" ry="' +
        ry +
        '" stroke-width=".95" opacity=".8" transform="rotate(' +
        (angle + 122 * t) +
        ' 193 109)"/>';
    }
    return (
      a +
      '<path d="M66 179L304 29" stroke="var(--accent)" opacity=".7"/><g stroke="none" fill="var(--accent)"><circle cx="66" cy="179" r="4"/><circle cx="304" cy="29" r="6"/><circle cx="193" cy="99" r="3.5"/></g></svg>'
    );
  }
  const q = (s) => root.querySelector(s),
    pane = q(".scroll"),
    search = q(".search");
  const saved = new Set(),
    drafts = new Map();
  let filter = false,
    records = [],
    turns = [],
    currentKey = null,
    initialized = false;
  function short(text, n) {
    if (text.length <= n) return text;
    const head = Array.from(text).slice(0, n).join("");
    const end = head.lastIndexOf(" ");
    return (end > n * 0.65 ? head.slice(0, end) : head).trimEnd() + "…";
  }
  const title = (item) =>
    short(
      (item.text || labels[item.action] || item.reason || "Запись").split(
        "\n",
      )[0],
      55,
    );
  const effects = {
    queued: "В очереди",
    prepared: "Подготовлено",
    duplicate: "Повтор удержан",
    confirmed: "Опубликовано",
    unknown: "Доставка не подтверждена",
    creation_failed: "Не отправлено",
    cancelled: "Отменено",
    read: "Прочитано",
    unavailable: "Источник недоступен",
  };
  const kind = (item) =>
    effects[item.effect]
      ? (labels[item.action] || "Threads") + " · " + effects[item.effect]
      :
    item.operation
      ? labels[item.action] || "Решение"
      : item.simulated
        ? "Симуляция"
        : "Threads";
  const key = (item) =>
    item.operation ? "decision:" + item.operation : "post:" + item.id;
  const dark = () => {
    const night =
      document.documentElement.dataset.theme === "dark" ||
      (!document.documentElement.dataset.theme &&
        matchMedia("(prefers-color-scheme: dark)").matches);
    document.body.classList.toggle("dark", night);
    $("theme").innerHTML = icon(night ? "sun" : "moon");
    $("theme").setAttribute(
      "aria-label",
      night ? "Светлая тема" : "Тёмная тема",
    );
  };
  q(".theme-toggle").addEventListener("click", dark);
  $("theme").onclick = () => q(".theme-toggle").click();
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", dark);
  dark();
  q(".initial").textContent = account[0].toUpperCase();
  q(".profile b").textContent = account;
  function panel(on) {
    $("rail").classList.toggle("open", on);
    q(".workspace").inert = on;
    if (on) $("close").focus();
  }
  $("burger").onclick = () => panel(true);
  $("close").onclick = () => panel(false);
  matchMedia("(max-width:780px)").onchange = () => panel(false);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") panel(false);
  });
  document.querySelectorAll("dialog").forEach((d) => {
    d.querySelector("button").onclick = () => d.close();
    d.onclick = (e) => {
      if (e.target === d) d.close();
    };
  });
  $("prefs").onclick = () => $("settings").showModal();
  $("control").onclick = () => $("management").showModal();
  function list() {
    const rail = $("posts");
    rail.replaceChildren();
    $("star").classList.toggle("active", filter);
    $("chat").classList.toggle("active", !selected && !filter);
    $("heading").textContent = filter
      ? "Сохранённое"
      : owner
        ? "Решения"
        : "Записи";
    for (const item of records) {
      if (filter && !saved.has(key(item))) continue;
      if (
        ![item.text, item.reason, kind(item)]
          .join(" ")
          .toLowerCase()
          .includes(search.value.trim().toLowerCase())
      )
        continue;
      const button = put(rail, "button", "", "record");
      button.disabled = !!pending || sending;
      const line = put(button, "div", "", "itemhead");
      put(line, "span", kind(item), item.action === "draft" ? "badge" : "");
      if (item.at)
        put(
          line,
          "span",
          new Date(item.at).toLocaleDateString("ru-RU", {
            day: "numeric",
            month: "short",
          }),
        );
      put(button, "strong", title(item));
      if (currentKey === key(item)) {
        button.classList.add("active");
        button.setAttribute("aria-current", "true");
      }
      button.onclick = () => choose(item);
    }
    if (!rail.children.length)
      put(
        rail,
        "p",
        search.value
          ? "Записей не найдено"
          : filter
            ? "Здесь будут закладки до закрытия страницы."
            : "Записей пока нет.",
        "empty",
      );
    $("save").hidden = !selected;
    $("save").setAttribute("aria-pressed", String(saved.has(currentKey)));
    $("save").setAttribute(
      "aria-label",
      saved.has(currentKey) ? "Убрать из сохранённого" : "Сохранить запись",
    );
  }
  $("star").onclick = () => {
    filter = !filter;
    search.value = "";
    list();
  };
  $("save").onclick = () => {
    if (saved.has(currentKey)) saved.delete(currentKey);
    else saved.add(currentKey);
    list();
  };
  $("find").onclick = () => {
    search.hidden = !search.hidden;
    search.value = "";
    list();
    if (!search.hidden) search.focus();
  };
  search.oninput = list;
  $("chat").onclick = () => {
    filter = false;
    search.value = "";
    choose(null);
  };
  $("unlink").onclick = () => choose(null);
  function choose(item) {
    if (pending || sending) return;
    drafts.set(currentKey, editor.value);
    selected = item;
    currentKey = item ? key(item) : null;
    editor.value = drafts.get(currentKey) || "";
    panel(false);
    display();
    pane.scrollTop = item ? 0 : pane.scrollHeight;
  }
  function read() {
    const item = selected;
    $("modalTitle").textContent = kind(item);
    q(".full").textContent = item.text || item.reason;
    const sources = $("sources");
    sources.replaceChildren();
    if (item.reason && item.text) put(sources, "p", item.reason);
    if (item.searched && !item.web?.length) put(sources, "small", "Был запрос в сеть. Ссылок нет.");
    if (item.delay != null) put(sources, "p", item.delay ? "Выбранный интервал — " + item.delay + " мин." : "Пауза до события");
    if (item.web?.length) {
      put(sources, "b", "Источники веб-поиска");
      const links = put(sources, "ul", "");
      for (const url of item.web) {
        if (!/^https?:\/\//i.test(url)) continue;
        const link = put(put(links, "li", ""), "a", url);
        link.href = url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
      }
    }
    if (item.receipt?.startsWith("simulated:"))
      put(sources, "small", "Получено подтверждение симулятора");
    if (item.sources?.length || item.changes?.length) {
      const more = put(sources, "details", "");
      put(more, "summary", "Источники и изменения");
      for (const source of item.sources || []) {
        put(more, "small", source.source || source.kind);
        put(more, "p", source.text);
      }
      for (const change of item.changes || [])
        put(more, "p", change.text + " · версия " + change.revision);
    }
    $("discuss").hidden = owner;
    $("sheet").showModal();
    $("sheet").scrollTop = 0;
  }
  $("discuss").onclick = () => {
    $("sheet").close();
    editor.focus();
  };
  function display() {
    list();
    $("trail").textContent = owner
      ? "Решения агента"
      : selected
        ? "Записи   /   Обсуждение"
        : "Личный чат";
    const reading = $("reading"),
      suggest = q(".suggest");
    reading.replaceChildren();
    suggest.replaceChildren();
    $("subject").hidden = !selected;
    q("#subject span").textContent = selected ? title(selected) : "";
    editor.placeholder = selected
      ? "Спросить об этой записи…"
      : "Написать сообщение…";
    if (selected) {
      const item = selected;
      const first = (item.text || "").split(/\n/)[0];
      const paper = put(reading, "article", "", "paper");
      const cover = put(paper, "div", "", "cover");
      cover.innerHTML = art(records.indexOf(item) % 3);
      const meta = put(cover, "div", "", "row meta");
      put(meta, "span", kind(item), item.action === "draft" ? "badge" : "");
      if (item.at)
        put(
          meta,
          "span",
          "· " +
            (first.length > 58
              ? new Date(item.at).toLocaleTimeString("ru-RU", {
                  hour: "2-digit",
                  minute: "2-digit",
                })
              : date(item.at)),
        );
      const headline =
        first.length <= 58
          ? first
          : item.at
            ? "Запись от " +
              new Date(item.at).toLocaleDateString("ru-RU", {
                day: "numeric",
                month: "long",
              })
            : "Из архива";
      put(cover, "h1", headline || kind(item));
      const copy = put(paper, "div", "", "copy");
      if (item.text && headline !== item.text)
        put(
          copy,
          "p",
          short(
            first === headline ? item.text.slice(first.length).trim() : first,
            220,
          ),
          "excerpt",
        );
      const more = put(
        copy,
        "button",
        item.operation ? "Подробнее" : "Читать целиком",
        "readmore",
      );
      more.insertAdjacentHTML("beforeend", icon("arrow"));
      more.onclick = read;
      if (item.reason) {
        const note = put(reading, "div", "", "note");
        note.innerHTML = icon("logo");
        const explanation = put(note, "div", "");
        put(explanation, "b", "Основание решения");
        put(explanation, "p", item.reason);
      }
    } else if (!turns.length) {
      const welcome = put(reading, "div", "", "welcome");
      welcome.innerHTML = icon("logo");
      put(welcome, "h1", owner ? "Решений пока нет" : "О чём поговорим?");
      if (!owner)
        put(welcome, "p", "Задайте вопрос или выберите запись в меню.");
    }
    if (!owner)
      for (const text of selected
        ? ["Объясни проще", "Что ты думаешь об этом сейчас?"]
        : ["Что тебя сейчас интересует?", "Что ты хочешь изучить?"]) {
        const b = put(suggest, "button", text);
        b.type = "button";
        b.onclick = () => {
          if (!pending && !sending) {
            editor.value += (editor.value ? " " : "") + text;
            editor.focus();
            resize();
          }
        };
      }
    resize();
  }
  function resize() {
    editor.rows = Math.min(
      4,
      Math.max(
        1,
        editor.value.split("\n").length,
        Math.ceil(editor.value.length / Math.max(22, editor.clientWidth / 9)),
      ),
    );
  }
  editor.oninput = resize;
  editor.onkeydown = (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      $("compose").requestSubmit();
    }
  };
  function render(data) {
    const management = owner ? data : data.management;
    $("control").hidden = owner || !management;
    $("chat").hidden = owner;
    $("private").hidden = owner;
    turns = data.turns || [];
    records = [
      ...(management?.decisions || []).map((item, i) => ({
        id: item.effect === "confirmed" ? item.receipt?.split(":")[2] : null,
        ...item,
        operation: item.operation || String(i + 1),
      })),
      ...(owner ? [] : (data.posts || []).filter(
        (post) => !management?.decisions?.some(
          (item) => item.effect === "confirmed" && item.receipt?.split(":")[2] === post.id
        ),
      )),
    ];
    if (management) renderOwner(management);
    if (!initialized) {
      currentKey = records[0]?.operation ? key(records[0]) : null;
      initialized = true;
    }
    selected = records.find((item) => key(item) === currentKey) || null;
    if (!management) {
      $("management").close();
      $("metrics").replaceChildren();
      stopped = undefined;
      $("wake").textContent = $("status").textContent = "";
    }
    if (!selected && currentKey && !pending) {
      currentKey = null;
      editor.value = drafts.get(null) || "";
    }
    display();
    if (!owner) renderChat(data);
  }

  function renderOwner(data) {
    const c = data.control;
    const checks = data.observations || [];
    const feed = checks.find((v) => v.mode === "system");
    $("lastFeed").textContent = feed ? date(feed.checked) + (feed.state === "ok" ? "" : " · неполные данные") : "Нет данных";
    $("watches").replaceChildren();
    for (const w of checks.filter((v) => v.mode !== "system"))
      put($("watches"), "p", w.source + " · " + date(w.checked) +
        (w.mode === "watch_wake" ? " · с пробуждением" : "") +
        (w.state === "unavailable" ? " · нет доступа" : ""));
    stopped = c.stopped;
    $("status").textContent = stopped ? "Остановлен" : "Запуск разрешён";
    $("wake").textContent = c.next_wake ? date(c.next_wake) : "По событию";
    $("switch").textContent = stopped ? "Возобновить" : "Остановить";
    $("switch").classList.toggle("resume", stopped);
    $("metrics").replaceChildren();
    for (const [title, value] of [
      ["Управление", stopped ? "Остановлено" : "Запуск разрешён"],
      ["Последняя проверка", date(c.observed)],
      [
        "Следующая возможность",
        c.next_wake === null ? "Пауза до события" : date(c.next_wake),
      ],
      ["Последнее публичное решение", date(c.last_public)],
      ["Ходы агента (без подсчёта запросов)", c.project_operations || 0],
      ["Операции с лимитом вызовов", c.pilot_slots || 0],
      ["Не подтверждено решений и отправок", c.unknown || 0],
      ["Ошибки", c.failed || 0],
      ["Последняя отправка в Threads", effects[data.decisions?.find(
        (item) => ["publish", "respond","comment_on"].includes(item.action)
      )?.effect] || "Пока нет"],
      ["Входящие", c.queued],
      ["Ожидают выполнения", c.outgoing],
      ["Ждут связи с Threads", c.delayed],
      ["Прерваны до отправки", c.interrupted],
      ["Архив профиля", c.inherited_posts],
      ["Последняя операция", labels[c.last_status] || c.last_status || "—"],
    ]) {
      put($("metrics"), "dt", title);
      put($("metrics"), "dd", value);
    }
  }
  let mode;
  function thought(action, initial = "") {
    if (pending || sending) return;
    mode = action;
    const lookup = mode === "search", view = mode === "common";
    $("thoughtTitle").textContent = view ? "Общая память" : lookup ? "Поиск в сети" : "Поделиться мыслью";
    $("thoughtHint").textContent = view ? "Эти записи доступны агенту и обоим участникам." :
      lookup ? "Агент может уточнять запрос, проверять источники и сохранять обезличенные темы в общей памяти для обоих участников и Threads. Справки останутся в личном чате." :
      "Проверьте текст. Он станет доступен обоим участникам и агенту для будущих публикаций. Удаление личной истории его не удалит.";
    $("thoughtForm").hidden = view;
    $("commonNotes").hidden = !view;
    $("thoughtText").value = initial;
    $("thoughtText").placeholder = lookup ? "Что найти?" : "Мысль без личных подробностей";
    $("thoughtSubmit").textContent = lookup ? "Найти и обсудить" : "Добавить в общую память";
    $("thought").showModal();
    if (!view) $("thoughtText").focus();
  }
  $("lookup").onclick = () => thought("search");
  $("shareIdea").onclick = () => thought("share");
  $("showCommon").onclick = () => thought("common");
  $("thoughtForm").onsubmit = async (e) => {
    e.preventDefault();
    const text = $("thoughtText").value.trim();
    if (!text || sending || pending || mode === "common") return;
    const action = mode;
    const payload = { action, text, confirmed: true };
    if (action === "search") {
      payload.action = "research";
      payload.id = crypto.randomUUID();
    }
    $("thoughtSubmit").disabled = true;
    try {
      await request("/api/messages", payload);
      $("thought").close();
      await refresh();
      if (action === "share") thought("common");
    } catch {
      $("thoughtHint").textContent = "Не удалось подтвердить сохранение. Проверьте историю перед повтором.";
    } finally { $("thoughtSubmit").disabled = false; }
  };
  let shelf, findVersion = 0;
  function material(parent, title, text, links = []) {
    const row = put(parent, "details", "");
    put(row, "summary", title);
    put(row, "p", text);
    for (const url of links) {
      if (!/^https?:\/\//i.test(url)) continue;
      const link = put(row, "a", url);
      link.href = url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
    }
  }
  $("library").onclick = () => {
    const reason = {fallback:"Резервная проверка",chosen:"Выбранное пробуждение",plan:"Ближайший план"};
    $("nextPlan").textContent = shelf.next_wake ? (reason[shelf.clock] || "Пробуждение") + " · " + date(shelf.next_wake) : "Пауза до события";
    const agenda = $("agenda"), entries = $("entries");
    agenda.replaceChildren();
    entries.replaceChildren();
    for (const p of shelf.plans || []) {
      put(agenda, "small", date(p.due));
      put(agenda, "p", p.topic);
    }
    for (const watch of shelf.watches || []) {
      if (watch.mode === "system") continue;
      put(agenda, "small", watch.mode === "watch_wake" ? "С пробуждением" : "Наблюдение");
      const state = {pending:"Жду первой проверки",ok:"Без изменений",changed:"Есть изменения",unavailable:"Источник недоступен"};
      put(agenda, "p", watch.source + " · " + state[watch.state] + " · " + date(watch.checked));
    }
    for (const item of shelf.library || []) {
      const area = item.visibility === "public" ? "Общее" : "Личное";
      material(entries, area + " · #" + item.ref + " · " + (item.query || item.term || "Попытка"), item.excerpt, item.urls);
    }
    if (!entries.childElementCount) put(entries, "p", "Сохранённых материалов пока нет.");
    $("book").showModal();
  };
  $("book").onclose = () => {
    findVersion++;
    $("matches").replaceChildren();
    $("entries").replaceChildren();
    $("findEntry").value = "";
  };
  $("chatArchive").onclick = () => findRows("@chat");
  $("postArchive").onclick = () => findRows("@posts");
  $("watchArchive").onclick = () => findRows("@watches");
  $("findForm").onsubmit = event => {
    event.preventDefault();
    findRows($("findEntry").value.trim());
  };
  async function findRows(query, offset = 0) {
    const version = ++findVersion, target = $("matches");
    target.textContent = "Ищу…";
    try {
      const data = await request("/api/messages", {action:"find", confirmed:true, text:offset ? "+" + offset + " " + query : query});
      if (version !== findVersion) return;
      target.replaceChildren();
      for (const row of data.matches) {
        if (row.id.startsWith("#") && !row.fragment) {
          const item = JSON.parse(row.text);
          material(target, row.id + " · " + (item.query || item.term || "Материал"), item.excerpt, item.urls);
          if (item.length > 4000) {
            const read = put(target,"button","Читать с начала · " + row.id,"link");
            read.type = "button";
            read.onclick = () => findRows(row.id + " +0");
          }
        } else material(target, short(row.text, 90), row.text);
      }
      if (!data.matches.length) target.textContent = "Совпадений нет.";
      const part = query.match(/^(#\d+) \+(\d+)$/);
      if (part && data.matches[0]?.fragment) {
        const pos = Number(part[2]);
        for (const [title,n] of [["Назад",pos-4000],["Далее",pos+4000]]) {
          if (n < 0 || (n > pos && Array.from(data.matches[0].text).length < 4000)) continue;
          const btn = put(target,"button",title,"link");
          btn.type = "button";
          btn.onclick = () => findRows(part[1] + " +" + n);
        }
      }
      for (const [label, next] of [["Назад", offset - 20], ["Ещё", offset + 20]]) {
        if (next < 0 || (next > offset && data.matches.length < 20)) continue;
        const btn = put(target,"button",label,"link");
        btn.type = "button";
        btn.onclick = () => findRows(query, next);
      }
    } catch {
      if (version === findVersion) target.textContent = "Не удалось выполнить поиск.";
    }
  };
  function researchAction(turn, action, title) {
    const button = put($("feed"), "button", title, "link");
    button.type = "button";
    button.onclick = () => {
      const payload = {action,id:turn.id,confirmed:true};
      if (action === "continue") payload.request = crypto.randomUUID();
      mutate(payload);
    };
  }
  function renderChat(data) {
    shelf = data;
    $("library").hidden = !data.library;
    $("mind").hidden = !data.shared;
    $("commonNotes").replaceChildren();
    for (const entry of [...(data.shared || []), ...(data.common || [])])
      put($("commonNotes"), "p", entry);
    if (!$("commonNotes").childElementCount)
      put($("commonNotes"), "small", "Общих записей пока нет.");
    $("memory").replaceChildren();
    for (const note of data.memory || []) {
      put($("memory"), "p", note.text + " · версия " + note.revision);
      if (data.shared) put($("memory"), "button", "Поделиться мыслью").onclick = () => {
        $("settings").close();
        thought("share", note.text);
      };
    }
    if (!data.memory?.length)
      put($("memory"), "small", "Личных записей пока нет.");
    for (const turn of data.turns) {
      const question = put($("feed"), "article", "", "bubble");
      if (turn.post) put(question, "small", "К записи «" + turn.post + "»");
      if (turn.scheduled) put(question, "small", "Агент вернулся к разговору");
      else put(question, "div", turn.text);
      if (turn.status === "running" || turn.status === "yielded") {
        if (turn.status === "yielded") {
          put($("feed"), "p", turn.reading ? "Ожидаю результат · " + (labels[turn.reading] || turn.reading) : labels.yielded, "activity");
          researchAction(turn,"cancel","Отменить");
          continue;
        }
        const step = turn.progress;
        const activity = {
          search: "Ищу в интернете",
          read: "Изучаю результаты",
          refine: "Обдумываю следующий шаг",
        }[step?.stage] || "Обдумываю ответ";
        put($("feed"), "p", activity + (step?.number ? " · поиск " + step.number : ""), "activity");
        if (turn.id) researchAction(turn,"cancel","Отменить этот запрос");
        continue;
      }
      if (turn.memory_status) put($("feed"), "small", "Тема не попала в общую память. " + (turn.memory_status === "withheld" ? "Не прошла проверку приватности." : turn.memory_status === "archived" ? "Позиция в архиве." : turn.memory_status === "conflict" ? "Позиция уже изменилась." : "Проверка недоступна."));
      if (turn.can_resume) researchAction(turn,"continue","Продолжить с сохранёнными материалами");
      if (turn.intention) put($("feed"), "p", "В общей памяти · " + turn.intention, "hint");
      if (turn.answer) put($("feed"), "article", turn.answer, "note reply");
      else put($("feed"), "small", turn.status === "no_action" ? "Без ответа" : labels[turn.status] || "Ответ недоступен");
      if (turn.followup) {
        const {status,action,effect} = turn.followup;
        put($("feed"), "small", "Самостоятельный ход · " +
          [action || status, effect].filter(Boolean).map(key => labels[key] || key).join(" · "));
      }
      if (turn.delay != null)
        put($("feed"), "small", turn.delay ? "При ответе агент назначил отдельное пробуждение через " + turn.delay + " мин. от этого решения" : "Агент снял таймер этого разговора");
      if (turn.web?.length || turn.queries?.length || turn.blocked || turn.failures) {
        const links = put($("feed"), "details", "", "research");
        links.dataset.turn = turn.id;
        const counts = [];
        if (turn.queries?.length) counts.push("Запросов · " + turn.queries.length);
        if (turn.web?.length) counts.push("Источников · " + turn.web.length);
        if (turn.blocked || turn.failures) counts.push("Пропущено · " + ((turn.blocked || 0) + (turn.failures || 0)));
        put(links, "summary", counts.join("   /   "));
        if (turn.materials?.some(item => item.query)) {
          for (const item of turn.materials) {
            if (!item.query || item.error === "private") continue;
            put(links, "small", (item.source ? labels[item.source] || item.source : "Веб-поиск") +
              (item.error ? " · нет результата" : ""));
            put(links, "p", item.query);
          }
        } else for (const query of turn.queries || []) put(links, "p", query);
        if (turn.blocked) put(links, "small", "Не отправлено из-за возможных личных данных · " + turn.blocked);
        if (turn.failures) put(links, "small", "Сбоев поиска · " + turn.failures);
        for (const url of turn.web || []) {
          if (!/^https?:\/\//i.test(url)) continue;
          const link = put(put(links, "p", ""), "a", url);
          link.href = url;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
        }
      }
    }
  }
  let suspendedPosition;
  function readingPosition() {
    return {
      top: pane.scrollTop,
      following: pane.scrollHeight - pane.clientHeight - pane.scrollTop < 4,
    };
  }
  function idleRefresh() {
    timer = setTimeout(() => refresh(), 30000);
  }
  async function refresh(remaining = 30) {
    if (sending) {
      if (root.hidden) timer = setTimeout(() => refresh(), 500);
      return;
    }
    clearTimeout(timer);
    const current = ++generation;
    try {
      const data = await request("/api/history");
      if (current !== generation || document.hidden) return;
      idleRefresh();
      const position = suspendedPosition || readingPosition();
      suspendedPosition = null;
      const firstLoad = !initialized;
      const expanded = new Set(Array.from($("feed").querySelectorAll("details[open]"), node => node.dataset.turn));
      $("feed").replaceChildren();
      render(data);
      for (const node of $("feed").querySelectorAll("details.research"))
        node.open = expanded.has(node.dataset.turn);
      root.hidden = false;
      const follow = firstLoad ? !selected : position.following;
      pane.scrollTop =
        follow && turns.length ? pane.scrollHeight : position.top;
      $("notice").textContent = pending
        ? "Проверьте доставку с прежним идентификатором."
        : "";
      if (
        !owner &&
        data.turns.some((t) => ["queued", "running", "yielded"].includes(t.status)
          || (remaining > 0 && (["queued","running"].includes(t.followup?.status) || ["queued","prepared"].includes(t.followup?.effect))))
      ) {
        if (remaining > 0 || data.turns.some(t => ["running","yielded"].includes(t.status)))
          { clearTimeout(timer); timer = setTimeout(() => refresh(Math.max(0, remaining - 1)), remaining > 0 ? 2000 : 5000); }
        else
          $("notice").textContent =
            "Ответ ещё не получен. Нажмите «Обновить» для проверки.";
      }
    } catch {
      if (current === generation && root.hidden && !document.hidden)
        return invalidate();
      if (current === generation) {
        clearTimeout(timer);
        idleRefresh();
        $("notice").textContent = "Не удалось обновить данные.";
      }
    }
  }
  async function mutate(data) {
    if (sending) return;
    sending = true;
    generation++;
    clearTimeout(timer);
    $("send").disabled = true;
    $("switch").disabled = true;
    $("erase").disabled = true;
    try {
      await request("/api/messages", data);
      if (!owner && ["send","erase"].includes(data.action)) {
        pending = null;
        editor.readOnly = false;
        editor.value = "";
        $("send").innerHTML = icon("up");
        $("send").setAttribute("aria-label", "Отправить");
        if (data.action === "send" && !root.hidden)
          pane.scrollTop = pane.scrollHeight;
        drafts.delete(currentKey);
        if (data.action === "erase") drafts.clear();
        resize();
        if (data.action === "erase") $("consent").checked = false;
      }
    } catch {
      if (pending) {
        $("send").textContent = "Проверить отправку";
        $("send").setAttribute("aria-label", "Проверить отправку");
      }
      $("notice").textContent =
        "Действие не подтверждено. Обновите данные и повторите проверку.";
      return;
    } finally {
      sending = false;
      $("erase").disabled = false;
      $("switch").disabled = false;
      $("send").disabled = false;
    }
    refresh();
  }

  $("compose").hidden = owner;
  if (owner) {
    $("management").classList.add("standalone");
    $("management").querySelector(".icon").hidden = true;
    $("management").setAttribute("open", "");
    const width = matchMedia("(max-width:780px)");
    function positionControls() {
      if (width.matches)
        q(".workspace").insertBefore($("management"), q(".dock"));
      else $("rail").insertBefore($("management"), q("nav"));
    }
    width.addEventListener("change", positionControls);
    positionControls();
    $("control").hidden = true;
  }
  $("compose").onsubmit = (event) => {
    event.preventDefault();
    if (sending || !editor.value.trim()) return;
    const context = selected?.operation
      ? "К решению от " +
        date(selected.at) +
        " («" +
        short(selected.text || selected.reason, 160) +
        "»):\n"
      : "";
    const text = context + editor.value;
    if (Array.from(text).length > 2048) {
      $("notice").textContent = "Сократите сообщение с цитатой до 2048 символов.";
      return;
    }
    pending ??= {
      action: "send",
      autonomy: true,
      id: crypto.randomUUID(),
      post: selected?.id || null,
      text,
      confirmed: true,
    };
    editor.readOnly = true;
    mutate(pending);
  };

  $("switch").onclick = () => {
    if (typeof stopped === "boolean") {
      if (!owner) $("management").close();
      mutate({ action: stopped ? "resume" : "stop" });
    }
  };
  $("refresh").onclick = () => refresh();
  $("erase").onclick = () => {
    if (
      confirm(
        "Удалить личные сообщения, материалы и память? Общие темы и планы останутся. Отменить удаление нельзя.",
      )
    ) {
      $("settings").close();
      mutate({ action: "erase", confirmed: true });
    }
  };
  $("leave").onclick = async () => {
    try {
      const response = await fetch("/logout", {
        method: "POST",
        headers: { "X-CSRF-Token": root.dataset.csrf },
      });
      if (response.ok) return invalidate();
    } catch {}
    $("notice").textContent = "Выход не подтверждён.";
  };
  window.addEventListener("pageshow", () => refresh());
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      suspendedPosition ??= readingPosition();
      generation++;
      clearTimeout(timer);
      $("feed").replaceChildren();
      root.querySelectorAll("dialog:modal").forEach((d) => d.close());
      root.hidden = true;
    } else {
      refresh();
    }
  });
  refresh();
})();
