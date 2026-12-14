"use strict";

const byId = (id) => document.getElementById(id);
const analysis = byId("analysis");
const analyzeButton = analysis.querySelector('button[type="submit"]');
const exampleButton = byId("try-example");
const termsAcceptance = byId("accept-terms");
const verification = byId("verification");
const result = byId("result");
const poolChoice = byId("pool-choice");
const poolSelect = byId("pool");
const pdfButton = byId("download-pdf");
const downloadStatus = byId("download-status");
const poolChoices = new Map();
let activeEvidence;

function status(form, message, state = "") {
  const output = form.querySelector(".status") || byId("analysis-status");
  output.textContent = message;
  output.dataset.state = state;
}

function add(parent, tag, text) {
  const element = document.createElement(tag);
  element.textContent = text;
  parent.append(element);
  return element;
}

function fields(id, entries) {
  const list = byId(id);
  list.replaceChildren();
  for (const [label, value] of entries) {
    const row = add(list, "div", "");
    add(row, "dt", label);
    add(row, "dd", value ?? "Unavailable");
  }
}

const tokenNames = new Map([
  ["EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "USDC"],
  ["7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU", "SAMO"],
  ["So11111111111111111111111111111111111111112", "Wrapped SOL"],
]);

function shortAddress(address) {
  return address.slice(0, 6) + "…" + address.slice(-6);
}

function tokenLabel(mint) {
  return tokenNames.get(mint) ?? "SPL " + shortAddress(mint);
}

function exactDecimal(value) {
  // Group the integer part as text. Keep the original fraction and exponent.
  return value?.replace(/^-?\d+/, (digits) => digits.replace(/\B(?=(\d{3})+(?!\d))/g, ","));
}

function usd(value) {
  return value == null ? null : "USD " + exactDecimal(value);
}

function utc(seconds) {
  if (seconds == null) return null;
  const date = new Date(Number(seconds) * 1000);
  return Number.isFinite(date.getTime()) ? date.toISOString().replace("T", " ").replace(".000Z", "Z")
    : seconds + " (Unix seconds)";
}

function parseReport(text) {
  return JSON.parse(text, (_key, value, context) =>
    typeof value === "number" && !Number.isSafeInteger(value) ? context?.source ?? value : value);
}

function render({ evidencia: evidence, sha256 }, file) {
  const facts = evidence.fatos_on_chain;
  const quote = evidence.estimativas;
  const limits = evidence.limitacoes;
  const coverage = limits.cobertura_horaria;
  const otherPools = evidence.escopo?.outras_pools_corroboradas;
  activeEvidence = file ? { file, sha256 } : undefined;
  byId("pair").textContent = tokenLabel(facts.mint) + " / " + tokenLabel(facts.mint_contraparte);
  byId("pair").title = facts.mint + " / " + facts.mint_contraparte;
  pdfButton.hidden = !file;
  pdfButton.disabled = false;
  downloadStatus.hidden = true;
  fields("facts", [
    ["Signature", facts.assinatura], ["Finalized slot", facts.slot],
    ["Event time (UTC)", facts.timestamp_utc], ["Transaction version", facts.versao_transacao],
    ["Selected pool", facts.pool], ["Priced mint", facts.mint], ["Counterparty mint", facts.mint_contraparte],
    ...(otherPools ? [["Other corroborated pools", otherPools.join(", ") || "None found"]] : []),
  ]);
  const amounts = byId("amounts");
  amounts.replaceChildren();
  for (const token of facts.quantidades) {
    const row = add(amounts, "tr", "");
    row.setAttribute("role", "row");
    const identity = add(row, "td", "");
    identity.setAttribute("role", "cell");
    const role = token.mint === facts.mint ? "Priced token" : "Counterparty";
    add(identity, "strong", tokenNames.get(token.mint) ?? "SPL token");
    add(identity, "span", role).className = "token-role";
    add(identity, "code", token.mint);
    for (const [label, value] of [
      ["Quantity", exactDecimal(token.quantidade)],
      ["Raw delta", exactDecimal(token.delta_bruto)],
      ["Account indices", token.indices_correspondentes.join(", ")],
    ]) {
      const cell = add(row, "td", "");
      cell.setAttribute("role", "cell");
      const mobileLabel = add(cell, "span", label);
      mobileLabel.className = "mobile-label";
      mobileLabel.setAttribute("aria-hidden", "true");
      add(cell, "code", value);
    }
  }
  fields("estimate", [
    ["Estimated pool-leg value", usd(quote.estimativa_usd)],
    ["Historical close per token", usd(quote.preco_historico_usd)],
    ["Candle closed (UTC)", utc(quote.candle_fim)],
    ["Age at event (seconds)", quote.defasagem_s],
  ]);
  fields("coverage", [
    ["Intervals without an eligible candle", coverage ? coverage.intervalos_sem_candle_elegivel + " of 24" : null],
    ["Lookback / interval", "24 hours / 1 hour"], ["Candles returned", coverage?.n],
    ["First candle start (UTC)", utc(coverage?.primeiro_inicio)],
    ["Last candle start (UTC)", utc(coverage?.ultimo_inicio)],
  ]);
  const descriptions = {
    estimada: "The estimate uses the last eligible traded candle closed before the event. It represents a historical valuation rather than the execution price.",
    sem_candle: "No eligible traded candle closed within 24 hours before the event.",
    ambigua: "Conflicting candles prevented a historical estimate.",
    indisponivel: "Historical pricing data was unavailable or could not be validated.",
  };
  const limitations = byId("limitations");
  limitations.replaceChildren();
  add(limitations, "li", descriptions[limits.cotacao_status]);
  for (const mint of limits.mints_com_contas_ambiguas) {
    add(limitations, "li", "Multiple SPL accounts match the delta for mint " + mint + ".");
  }
  add(limitations, "li", "Discovery depends on indexed trades and may miss other route legs.");
  byId("download").hidden = !file;
  byId("exports-paused").hidden = Boolean(file);
  byId("digest").hidden = !file;
  fields("digest", file ? [["Evidence SHA-256", sha256]] : []);
  result.hidden = false;
}

async function post(path, body, headers = {}, timeout = 10000) {
  return fetch(path, {
    method: "POST", headers: { "Content-Type": "application/json", ...headers }, body,
    signal: AbortSignal.timeout(timeout),
  });
}

poolSelect.addEventListener("change", () => {
  const choice = poolChoices.get(poolSelect.value);
  activeEvidence = undefined;
  if (choice) render(choice.report, choice.file);
  else result.hidden = true;
});

exampleButton.addEventListener("click", () => {
  byId("signature").value = exampleButton.dataset.signature;
  analysis.requestSubmit();
});

analysis.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (analyzeButton.disabled) return;
  if (!termsAcceptance.reportValidity()) return;
  result.hidden = true;
  activeEvidence = undefined;
  poolChoices.clear();
  poolChoice.hidden = true;
  const signature = byId("signature").value.trim();
  if (!/^[1-9A-HJ-NP-Za-km-z]{64,88}$/.test(signature)) {
    status(analysis, "Enter a valid base58 Solana transaction signature.", "error");
    return;
  }
  analyzeButton.disabled = true;
  exampleButton.disabled = true;
  status(analysis, "Looking up the finalized transaction and indexed pool trades…");
  try {
    const response = await post("/api/analyze", JSON.stringify({
      signature, accept_terms: termsAcceptance.checked, terms_version: termsAcceptance.value,
    }), {}, 35000);
    if (!response.ok) {
      const data = parseReport(await response.text());
      if (response.status === 409 && data.scope === "pool_leg") {
        poolSelect.replaceChildren();
        add(poolSelect, "option", "Select a pool").value = "";
        for (const report of data.pools) {
          const pool = report.evidencia.fatos_on_chain.pool;
          const canonical = data.downloads?.[pool];
          const file = canonical && new Blob([canonical], { type: "application/json" });
          poolChoices.set(pool, { report, file });
          const { mint, mint_contraparte } = report.evidencia.fatos_on_chain;
          add(poolSelect, "option", shortAddress(pool) + " · " +
            tokenLabel(mint) + " / " + tokenLabel(mint_contraparte)).value = pool;
        }
        poolChoice.hidden = false;
        status(analysis, data.message);
        poolSelect.focus();
      } else {
        if (response.status === 403 && data.terms_version) termsAcceptance.checked = false;
        status(analysis, data.message, response.status === 404 ? "unavailable" : "error");
      }
      return;
    }
    const file = await response.blob();
    const report = parseReport(await file.text());
    render(report, report.sha256 ? file : undefined);
    status(analysis, "Analysis ready.");
  } catch (error) {
    const message = error.name === "TimeoutError" ? "Analysis timed out. Try again."
      : "Analysis could not be completed. Try again.";
    status(analysis, message, "error");
  } finally {
    analyzeButton.disabled = false;
    exampleButton.disabled = false;
  }
});

function download(file, name) {
  const url = URL.createObjectURL(file);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

byId("download").addEventListener("click", () => {
  if (activeEvidence) download(activeEvidence.file, "lexchain-evidence.json");
});

pdfButton.addEventListener("click", async () => {
  const evidence = activeEvidence;
  if (!evidence || pdfButton.disabled) return;
  pdfButton.disabled = true;
  downloadStatus.hidden = true;
  try {
    const response = await post("/api/pdf", evidence.file, { "X-Expected-SHA256": evidence.sha256 });
    if (!response.ok) throw new Error("PDF export failed");
    const pdf = await response.blob();
    if (evidence === activeEvidence) download(pdf, "lexchain-evidence.pdf");
  } catch {
    if (evidence === activeEvidence) {
      downloadStatus.dataset.state = "error";
      downloadStatus.textContent = "The PDF could not be generated. Try again.";
      downloadStatus.hidden = false;
    }
  } finally {
    if (evidence === activeEvidence) pdfButton.disabled = false;
  }
});

verification.addEventListener("submit", async (event) => {
  event.preventDefault();
  const file = byId("file").files[0];
  const reference = byId("reference").value.trim().toLowerCase();
  if (!file || file.size === 0 || file.size > 64 * 1024) {
    status(verification, "Choose a non-empty JSON file up to 64 KiB.", "error");
    return;
  }
  if (reference && !/^[0-9a-f]{64}$/.test(reference)) {
    status(verification, "Enter a 64-character hexadecimal SHA-256.", "error");
    return;
  }
  const button = verification.querySelector("button");
  button.disabled = true;
  status(verification, "Verifying evidence…");
  try {
    const headers = reference ? { "X-Expected-SHA256": reference } : {};
    const response = await post("/api/verify", file, headers);
    const data = await response.json();
    if (!response.ok) {
      status(verification, data.message, "error");
      return;
    }
    const label = reference ? "Trusted reference matched." : "Embedded digest matched.";
    status(verification, "Evidence verified. " + label + " SHA-256 " + data.sha256);
  } catch {
    status(verification, "Verification could not be completed. Try again.", "error");
  } finally {
    button.disabled = false;
  }
});
