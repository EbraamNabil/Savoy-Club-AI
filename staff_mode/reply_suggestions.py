import json
import re
from pathlib import Path

from config import PROJECT_ROOT
from common.llm_provider import LLMProvider


KNOWLEDGE_PATH = (
    PROJECT_ROOT
    / "data"
    / "reply_knowledge"
    / "reply_scenarios_final.jsonl"
)

MAX_SCENARIOS = 4
MAX_CONTENT_LENGTH = 1800

AWARD_POINTS_GUIDE_URL = (
    "https://github.com/EbraamNabil/Savoy-Club-AI/blob/main/"
    "data/reply_knowledge/award_points_redemption_guide.pdf"
)
SAVOY_CLUB_EMAIL = "SavoyClub@savoy-sharm.com"


STOPWORDS = {
    "could", "would", "should", "please", "thank", "thanks",
    "you", "your", "yours", "my", "me", "we", "our", "us",
    "i", "am", "is", "are", "was", "were", "be", "been",
    "the", "a", "an", "and", "or", "but", "to", "of",
    "in", "on", "at", "for", "from", "with", "by", "as",
    "it", "this", "that", "these", "those", "do", "does",
    "did", "can", "will", "may", "might", "have", "has",
    "had", "if", "how", "what", "when", "where", "who",
    "which", "kindly", "hello", "dear", "regards",
    "savoy", "club"
}

def _tokenize(text):
    """Normalize text and remove common non-informative words."""
    tokens = set(re.findall(r"[a-z0-9]+", str(text).lower()))
    return tokens - STOPWORDS


def _load_scenarios():
    """Load approved writing examples from the finalized JSONL file."""
    if not KNOWLEDGE_PATH.exists():
        raise FileNotFoundError(
            f"Reply knowledge base not found: {KNOWLEDGE_PATH}"
        )

    scenarios = []

    with KNOWLEDGE_PATH.open("r", encoding="utf-8") as file:
        for line_number, line in enumerate(file, start=1):
            if not line.strip():
                continue

            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"Invalid JSON on line {line_number}"
                ) from exc

            required_fields = {
                "scenario_id",
                "topic",
                "scenario",
                "content",
                "source",
                "source_type",
                "verification_required",
            }

            if not required_fields.issubset(item):
                continue

            if item["verification_required"] is not True:
                continue

            scenarios.append(item)

    if not scenarios:
        raise ValueError("No valid verified-reference scenarios found.")

    return scenarios


def _retrieve_scenarios(
    question,
    conversation_context="",
    previous_replies=None,
):
    """Retrieve relevant writing examples using lexical similarity."""
    scenarios = _load_scenarios()

    query_tokens = _tokenize(
        f"{question} {conversation_context}"
    )

    previous_replies = previous_replies or []
    previous_text = " ".join(map(str, previous_replies[-4:]))
    previous_tokens = _tokenize(previous_text)

    scored = []

    for item in scenarios:
        searchable_text = " ".join([
            str(item.get("topic", "")),
            str(item.get("scenario", "")),
            str(item.get("content", "")),
        ])

        scenario_tokens = _tokenize(searchable_text)

        if not scenario_tokens:
            continue

        overlap = len(query_tokens & scenario_tokens)
        score = overlap / max(len(query_tokens), 1)

        previous_overlap = len(previous_tokens & scenario_tokens)
        score -= 0.15 * (
            previous_overlap / max(len(previous_tokens), 1)
        )

        if overlap:
            scored.append((score, item))

    scored.sort(key=lambda x: x[0], reverse=True)

    return [item for _, item in scored[:MAX_SCENARIOS]]


def _build_manual_context(scenarios):
    """Build context while explicitly treating examples as historical."""
    blocks = []

    for index, item in enumerate(scenarios, start=1):
        content = str(item.get("content", ""))[:MAX_CONTENT_LENGTH]

        blocks.append(
            f"Writing example {index}\n"
            f"Topic: {item.get('topic', '')}\n"
            f"Scenario: {item.get('scenario', '')}\n"
            f"Historical example:\n{content}\n"
            f"Source: {item.get('source', '')}\n"
            f"Verification required: YES"
        )

    return "\n\n---\n\n".join(blocks)


def _parse_suggestions(raw_response):
    """Parse and validate exactly three generated reply options."""
    if isinstance(raw_response, dict):
        data = raw_response
    else:
        text = str(raw_response).strip()
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
        data = json.loads(text)

    suggestions = data.get("suggestions", [])

    if not isinstance(suggestions, list) or len(suggestions) != 3:
        raise ValueError("The model must return exactly three suggestions.")

    parsed = []

    for item in suggestions:
        if not isinstance(item, dict):
            raise ValueError("Invalid suggestion format.")

        label = str(item.get("label", "")).strip()
        reply = str(item.get("reply", "")).strip()

        if not label or not reply:
            raise ValueError("A suggestion is missing its label or reply.")

        parsed.append({
            "label": label,
            "reply": reply,
        })

    return parsed


def _is_award_points_enquiry(text):
    """Identify Award Points questions, excluding status-points-only enquiries."""
    text = str(text or "").lower()

    if (
        re.search(r"\bstatus points?\b", text)
        and not re.search(
            r"\b(award points?|reward points?|points? balance|redeem(?:ing|ed|ption)?)\b",
            text,
        )
    ):
        return False

    return bool(re.search(
        r"\b(points?|award points?|reward points?|redemption|redeem(?:ing|ed)?|"
        r"complimentary night|free night)\b",
        text,
    ))


def _append_award_points_guidance(suggestions, guest_question, conversation_context=""):
    """Remove the retired voucher-nomination claim and enforce a clear guide/contact footer."""
    combined_text = f"{guest_question} {conversation_context}"

    if not _is_award_points_enquiry(combined_text):
        return suggestions

    guide_section = (
        "**Award Points Redemption Guide**\n"
        "For the full list of rewards, points required, and applicable conditions, "
        "please refer to our guide:\n"
        f"{AWARD_POINTS_GUIDE_URL}"
    )
    support_section = (
        "**Need help from the Savoy Club Team?**\n"
        "Choose either one of the following channels:\n"
        f"- **Email:** {SAVOY_CLUB_EMAIL}\n"
        "- **Support Ticket:** Submit a support ticket through the Savoy Club Assistant.\n"
        "You only need to use one channel; you do not need to use both."
    )

    for suggestion in suggestions:
        reply = suggestion["reply"].strip()

        # Remove complete paragraphs containing the withdrawn five-member
        # voucher claim, even when the model wraps the sentence across lines.
        paragraphs = re.split(r"\n\s*\n", reply)
        kept_paragraphs = []
        for paragraph in paragraphs:
            lower = paragraph.lower()
            withdrawn_claim = (
                re.search(r"\b(nominate|nominating|nomination|designate|designating)\b", lower)
                and re.search(r"\b(5|five)\b", lower)
                and re.search(r"\b(members?|vouchers?)\b", lower)
            ) or bool(re.search(
                r"\b(up to 5|up to five)\b.{0,100}\b(other )?members?\b",
                lower,
                re.DOTALL,
            ))
            # Remove model-generated contact paragraphs; one canonical,
            # verified Email-or-Ticket block is appended below.
            duplicate_contact = bool(re.search(
                r"(savoyclub@savoy-sharm\.com|support ticket|savoy club assistant)",
                lower,
            ))
            if not withdrawn_claim and not duplicate_contact:
                kept_paragraphs.append(paragraph)

        reply = "\n\n".join(kept_paragraphs).strip()

        # Ensure the guide is present once.
        if AWARD_POINTS_GUIDE_URL not in reply:
            reply = f"{reply}\n\n{guide_section}"
        elif "Award Points Redemption Guide" not in reply:
            reply = re.sub(
                re.escape(AWARD_POINTS_GUIDE_URL),
                f"**Award Points Redemption Guide**\n{AWARD_POINTS_GUIDE_URL}",
                reply,
                count=1,
            )

        # Always append the canonical support block. This avoids accepting
        # incomplete model-generated mentions of email or tickets.
        reply = re.sub(
            r"(?is)(?:\*\*Need help from the Savoy Club Team\?\*\*.*)$",
            "",
            reply,
        ).rstrip()
        reply = f"{reply}\n\n{support_section}"

        suggestion["reply"] = reply

    return suggestions

def generate_reply_suggestions(
    guest_question,
    conversation_context="",
    previous_replies=None,
    guest_name="",
    guest_email="",
):
    """
    Generate three editable reply drafts.

    The caller must pass conversation context only when guest consent
    has been obtained. Generated replies are never sent automatically.
    """
    if not str(guest_question).strip():
        raise ValueError("Guest question cannot be empty.")

    scenarios = _retrieve_scenarios(
        guest_question,
        conversation_context,
        previous_replies,
    )

    if not scenarios:
        raise ValueError(
            "No relevant writing examples found. "
            "Please draft the reply manually."
        )

    manual_context = _build_manual_context(scenarios)

    prompt = f"""
You are helping Savoy Club staff draft professional guest replies.

IMPORTANT RULES:
1. The training manual is a source of writing examples only.
   It is NOT an approved source of current operational policies.
2. Treat every policy statement, service description, and factual
   claim inside the manual examples as unverified historical content.
3. NEVER confirm or deny whether a service, facility, online portal,
   benefit, booking option, or procedure currently exists.
4. NEVER turn a historical example into a current policy statement.
5. If the guest asks whether something is currently available,
   explain politely that the team will check the latest information.
6. Do not use phrases such as "currently unavailable",
   "we do not offer", "is not available", or "is not part
   of the Savoy Club offering" unless current approved evidence
   is explicitly supplied in the ticket.
7. If information is missing, use neutral wording and ask the
   staff member to verify it before confirming anything.
8. Never invent guest details, account status, points, expiry,
   prices, eligibility, benefits, discounts, or completed actions.
9. Never promise an outcome or timeframe that is not confirmed.
10. Ask only for information genuinely needed to handle the request.
10a. Use the ticket metadata and guest message as information already
     supplied by the guest. Never ask again for the registered email
     address or full name when it is already present in the ticket.
10b. For a points-balance request, if the registered email is present,
     explain that staff can use it to search for the membership record.
     You may ask for the membership number as an OPTIONAL additional
     identifier, but do not make the guest repeat the email.
10c. Create three genuinely useful drafts for a points-balance request:
     - Draft 1: an initial acknowledgement using the guest's supplied
       name/email, explaining that staff can search by that email and
       asking for the membership number only if readily available.
     - Draft 2: a complete account-summary template for staff to use
       AFTER they independently locate and verify the guest's record.
       Include placeholders for membership level, membership number,
       available points, and each points-expiry date/amount.
     - Draft 3: an alternative polished account-summary layout based
       on the historical account-summary style in the writing examples,
       also using placeholders for every account-specific value.
10d. Drafts 2 and 3 MUST clearly be verification-dependent templates.
     Never claim that the account was found, checked, or verified.
     Never fill placeholders with values from historical examples.
10e. Historical examples may guide wording, structure, and tone only.
     Any policy text (including the 15-month validity statement) must
     be inserted only after staff confirms it is current and applicable.
     Otherwise use [INSERT CURRENT VERIFIED POINTS VALIDITY TERMS].
10f. Do not promise response times or use words such as "promptly"
     or "as soon as possible" unless a verified timeframe is provided.
10g. Address only the guest's actual question. Do not introduce
     expiry details, redemption, or other topics unless relevant.
11. Keep replies warm, courteous, professional, and concise.
12. Make the three options meaningfully different and appropriate
    to the stage of the request, not merely three paraphrases.
13. Do not mention AI, prompts, retrieval, or the training manual.
14. Do not invent names, contact details, policies, or signatures.
15. These are drafts for staff review. Never claim that a reply
    has been sent or that an action has been completed.
16. For every Award Points or redemption enquiry, answer with a clear,
    guest-friendly structure using short headings and concise explanations.
    Use a brief introduction, then headings such as "Redemption Options",
    "How to Redeem", and "Need Further Assistance?" where relevant.
17. Use ONLY the following confirmed facts for this general redemption enquiry:
    - Free-night rewards are on bed-and-breakfast basis at Savoy and Royal Savoy,
      and all-inclusive basis at Sierra.
    - A free night may not exceed 35% of the total consecutive eligible nights
      and must be used for the final night(s) of that stay.
    - Early check-in from 6:00 AM requires 1,500 points at Savoy and Sierra.
    - Late check-out up to 6:00 PM requires 1,400 points at Savoy and Royal Savoy,
      or 1,100 points at Sierra. Do NOT assign 1,100 points to Royal Savoy.
    - Early check-in and late check-out are subject to availability.
    - Room-upgrade options and all other reward costs must be taken from the
      Award Points Redemption Guide; do not invent or generalize exclusions.
    - Points are automatically voided if a reservation is refunded.
    - Voucher validity is 3 months from issue, if voucher validity is relevant.
18. NEVER mention nominating, assigning, or adding up to five other members
    to receive vouchers. This information has been withdrawn and must not
    appear in any generated guest reply.
19. Do not invent redemption rules, prices, hotel-specific conditions,
    voucher recipients, or eligibility requirements. If a detail is not
    included in the confirmed facts or guide, refer the guest to the guide
    or say the team can verify it.
20. For every Award Points enquiry, the application appends the official
    guide link and a complete support block with BOTH email and ticket
    options. The guest must be told to choose one channel only.
    Do not write a separate or duplicate guide/contact footer yourself.

HISTORICAL WRITING REFERENCES:
{manual_context}

GUEST QUESTION:
{guest_question}

TICKET GUEST NAME:
{guest_name or "Not supplied"}

TICKET REGISTERED EMAIL:
{guest_email or "Not supplied"}

CONVERSATION CONTEXT:
{conversation_context or "No additional context supplied."}

PREVIOUS STAFF REPLIES:
{previous_replies or "None supplied."}

FINAL COMPLIANCE CHECK — MANDATORY:
- All three replies must answer ONLY the guest's actual question.
- If the ticket already contains the guest's name/email, do not ask
  for those details again in Draft 1.
- For a points-balance request, make Drafts 2 and 3 account-summary
  templates with explicit placeholders, not fabricated account results.
- Do not copy any real-looking membership number, name, points total,
  membership level, or expiry date from a historical writing example.
- Include the 15-month validity wording only if staff has supplied
  current verified policy text; otherwise use the validity placeholder.
- Do NOT use unverified response-time promises.
- For Award Points redemption enquiries, use short, attractive headings and
  concise explanations; do not produce a long unstructured list.
- Never mention nomination of five members for vouchers.
- Use 1,100 late-check-out points ONLY for Sierra, never Royal Savoy.
- Leave the guide link and support-channel footer to the application.
- Before returning JSON, check all three drafts against these rules.

Return valid JSON only, in this exact structure:
{{
  "suggestions": [
    {{"label": "Initial reply – use supplied email", "reply": "..."}},
    {{"label": "Verified account summary – detailed", "reply": "..."}},
    {{"label": "Verified account summary – alternative format", "reply": "..."}}
  ]
}}
"""

    provider = LLMProvider()
    raw_response = provider.generate_response(prompt)

    suggestions = _parse_suggestions(raw_response)

    return _append_award_points_guidance(
        suggestions,
        guest_question=guest_question,
        conversation_context=conversation_context,
    )
