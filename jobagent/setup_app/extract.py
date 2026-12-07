"""Pulls contact details, skills, title suggestions and fact drafts out of a resume. Rule-based, no LLM, no network."""
import io
import re

SKILLS = """python sql pyspark spark pandas numpy scikit-learn pytorch tensorflow keras langchain langgraph llamaindex
crewai autogen rag retrieval embeddings embedding vector faiss pinecone chroma weaviate qdrant milvus elasticsearch
opensearch fine-tuning lora qlora peft rlhf prompt-engineering llm llms openai gemini claude anthropic huggingface
transformers bert nlp computer-vision opencv yolo mlops mlflow kubeflow airflow docker kubernetes aws azure gcp
vertex-ai sagemaker fastapi flask django postgresql mongodb redis kafka databricks snowflake dbt tableau power-bi
feature-engineering xgboost lightgbm time-series forecasting a/b-testing statistics evaluation agents mcp
speech ocr recommendation ranking search-relevance git ci/cd terraform react typescript java scala go rust c++""".split()

# family -> (title list, skills/terms that hint at it)
FAMILIES = {
    "generative_ai": (["Generative AI Engineer", "GenAI Engineer", "LLM Engineer", "Applied AI Engineer"],
                      {"llm", "llms", "langchain", "openai", "gemini", "claude", "prompt-engineering", "fine-tuning", "rag"}),
    "agentic": (["Agentic AI Engineer", "AI Agent Engineer", "AI Systems Engineer"],
                {"langgraph", "crewai", "autogen", "agents", "mcp"}),
    "rag_search": (["RAG Engineer", "Retrieval Engineer", "Search Relevance Engineer"],
                   {"rag", "retrieval", "vector", "faiss", "pinecone", "elasticsearch", "opensearch", "embeddings", "embedding"}),
    "core_ai_ml": (["AI Engineer", "Machine Learning Engineer"], {"pytorch", "tensorflow", "scikit-learn", "mlops", "nlp"}),
    "data_science": (["Data Scientist", "Senior Data Scientist"], {"pandas", "statistics", "xgboost", "forecasting", "a/b-testing", "sql"}),
    "client_facing": (["Forward Deployed Engineer", "AI Solutions Engineer"], set()),
}
BULLET = re.compile(r"^\s*(?:[•●▪◦·\-–*]|\\item)\s+(.*\S)")
DEFAULT_AI_KEYWORDS = ["LLM", "RAG", "retrieval", "agent", "embedding", "vector", "GenAI", "generative"]


def read_text(filename: str, data: bytes) -> str:
    name = filename.lower()
    if name.endswith(".pdf"):
        from pypdf import PdfReader

        return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)
    if name.endswith((".tex", ".txt", ".md")):
        return data.decode("utf-8", errors="replace")
    raise ValueError("Upload a .pdf, .tex, .txt or .md file")


def _terms_in(text: str) -> list[str]:
    low = text.lower().replace("_", "-")
    found = []
    for s in SKILLS:
        pat = r"(?<![\w+#])" + re.escape(s).replace(r"\-", r"[- ]?") + r"(?![\w+#])"
        if re.search(pat, low):
            found.append(s)
    return found


def contact(text: str) -> dict:
    email = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text)
    phone = re.search(r"(\+?\d[\d\s().-]{8,}\d)", text)
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    name = next((l for l in lines[:5] if re.fullmatch(r"[A-Za-z][A-Za-z .'-]{2,40}", l) and len(l.split()) <= 4), "")
    parts = name.split()

    def link(host):
        m = re.search(r"(?:https?://)?(?:www\.)?" + re.escape(host) + r"/[\w./-]+", text)
        return ("https://" + m.group(0).split("://")[-1]) if m else ""

    return {"first_name": parts[0] if parts else "", "last_name": " ".join(parts[1:]),
            "email": email.group(0) if email else "", "phone": phone.group(1).strip() if phone else "",
            "linkedin": link("linkedin.com"), "github": link("github.com")}


def years_of_experience(text: str) -> int | None:
    nums = [int(n) for n in re.findall(r"(\d{1,2})\+?\s*(?:years|yrs)", text, re.I)]
    return max(nums) if nums else None


def fact_drafts(text: str) -> list[dict]:
    facts, source, n = [], "", 0
    for line in text.splitlines():
        m = BULLET.match(line)
        if m and len(m.group(1)) > 25:
            n += 1
            body = re.sub(r"\s+", " ", m.group(1)).strip()
            slug = re.sub(r"[^a-z0-9]+", "-", source.lower()).strip("-")[:14] or "resume"
            facts.append({"id": f"{slug}-{n:03d}", "source": source or "Resume", "text": body,
                          "skills": _terms_in(body)})
        elif line.strip() and not m and len(line.strip()) < 80:
            source = re.split(r"\s+[|–—-]\s+|\s{2,}", line.strip())[0]
    return facts


def analyse(filename: str, data: bytes) -> dict:
    text = read_text(filename, data)
    if len(text.strip()) < 100:
        raise ValueError("Could not read text from this file (scanned image?). Upload a text PDF or .tex.")
    skills = _terms_in(text)
    titles = {}
    for fam, (names, hints) in FAMILIES.items():
        if fam == "client_facing" or hints & set(skills):
            titles[fam] = names
    if not titles:
        titles["core_ai_ml"] = FAMILIES["core_ai_ml"][0]
    ai = [k for k in DEFAULT_AI_KEYWORDS if k.lower() in text.lower()] or DEFAULT_AI_KEYWORDS
    return {"contact": contact(text), "years": years_of_experience(text), "skills": skills, "titles": titles,
            "ai_keywords": ai, "facts": fact_drafts(text), "chars": len(text),
            "has_tailor_markers": "%%TAILOR" in text}
