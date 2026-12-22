// Proposed actions: drafts from the analyst or from a person, and the approve and reject buttons.
import { h, fresh, post, monthLabel } from "./util.js";

const STATUS = { proposed: "Waiting for a decision", approved: "Approved", rejected: "Rejected" };
export const RECORD_ONLY = "Approving only records your decision here. Nothing outside PropIntel changes.";

/** One proposed action. It redraws itself after a decision. */
export function proposalCard(item) {
  const card = h("div", { class: "proposal" });
  const draw = (p, message) => {
    const decide = (decision) => async () => {
      card.querySelectorAll("button").forEach((b) => { b.disabled = true; });
      try { draw(await post(`proposals/${p.proposal_id}/decision`, { decision })); } catch (error) { draw(p, error.message); }
    };
    card.replaceChildren(
      h("div", { class: "flag-head" }, h("strong", { text: `${p.title}, ${p.property_id.replaceAll("-", " ")}, ${monthLabel(p.month)}` }),
        h("span", { class: `pill ${p.status === "proposed" ? "medium" : "low"}`, role: "status", text: STATUS[p.status] })),
      h("p", { class: "muted small" }, p.source === "agent" ? "Drafted by the AI analyst. Evidence: " : "Drafted from the recommended actions. Evidence: ",
        p.evidence_ids.map((id) => h("code", { text: `${id} ` }))));
    if (p.status === "proposed") {
      card.append(h("div", { class: "chips" }, h("button", { type: "button", class: "btn", onclick: decide("approved"), text: "Approve" }),
        h("button", { type: "button", class: "btn", onclick: decide("rejected"), text: "Reject" })), h("p", { class: "muted small", text: RECORD_ONLY }));
    }
    if (message) card.append(h("p", { class: "state error", role: "alert", text: message }));
  };
  draw(item);
  return card;
}

/** A button that drafts a recommended action and shows it in `list`. */
export function proposeButton(action, propertyId, month, list) {
  const button = h("button", { type: "button", class: "btn small", text: "Propose this action", onclick: async () => {
    button.disabled = true;
    try {
      const made = await post("proposals", { action, property_id: propertyId, month });
      list.replaceChildren(proposalCard(made));
      button.textContent = "Proposed";
    } catch (error) {
      button.disabled = false;
      list.replaceChildren(h("p", { class: "state error", role: "alert", text: error.message }));
    }
  } });
  return button;
}

/** Everything proposed in this session, newest first. */
export async function myProposals(target) {
  let rows = [];
  try { rows = (await fresh("proposals")).rows; } catch { return; }
  if (rows.length) target.replaceChildren(h("h2", { text: "Your proposed actions" }), ...rows.map(proposalCard));
  target.hidden = !rows.length;
}
