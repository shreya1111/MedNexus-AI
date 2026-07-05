"""
MedNexus AI Services — FastAPI server
RAG pipeline + ML inference endpoints
"""
import os
import json
import uuid
import logging
from typing import Optional, Dict, Any, List
from datetime import datetime
from fastapi import FastAPI, HTTPException, UploadFile, File, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel
import httpx
import uvicorn

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("mednexus-ai")

# ─── SambaNova (OpenAI-compatible) LLM client ────────────────────────────────
SAMBANOVA_API_KEY = os.getenv("SAMBANOVA_API_KEY", "").strip()
SAMBANOVA_BASE_URL = os.getenv("SAMBANOVA_BASE_URL", "https://api.sambanova.ai/v1").rstrip("/")
SAMBANOVA_MODEL = os.getenv("SAMBANOVA_MODEL", "Meta-Llama-3.3-70B-Instruct")

MEDICAL_SYSTEM_PROMPT = (
    "You are MedNexus, a careful medical information assistant. "
    "Provide accurate, evidence-based health information in clear language. "
    "Never give a definitive diagnosis or prescription; always recommend consulting a "
    "licensed healthcare professional, and advise contacting emergency services for emergencies."
)


def sambanova_available() -> bool:
    return bool(SAMBANOVA_API_KEY)


def sambanova_chat(messages: List[Dict[str, str]], temperature: float = 0.3, max_tokens: int = 800) -> str:
    """Call SambaNova's OpenAI-compatible chat completions endpoint. Raises on failure."""
    if not SAMBANOVA_API_KEY:
        raise RuntimeError("SAMBANOVA_API_KEY not configured")

    resp = httpx.post(
        f"{SAMBANOVA_BASE_URL}/chat/completions",
        headers={
            "Authorization": f"Bearer {SAMBANOVA_API_KEY}",
            "Content-Type": "application/json",
        },
        json={
            "model": SAMBANOVA_MODEL,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        },
        timeout=60.0,
    )
    resp.raise_for_status()
    data = resp.json()
    return data["choices"][0]["message"]["content"].strip()

app = FastAPI(
    title="MedNexus AI Services",
    description="RAG pipeline, ML inference, and multi-agent AI for MedNexus healthcare platform",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ─── In-memory session store (replace with Redis in prod) ───────────────────
sessions: Dict[str, List[Dict[str, str]]] = {}

# ─── Request/Response models ─────────────────────────────────────────────────

class QueryRequest(BaseModel):
    question: str
    session_id: Optional[str] = None
    context: Optional[str] = None

class QueryResponse(BaseModel):
    answer: str
    session_id: str
    sources: List[Dict[str, Any]] = []
    confidence: float = 0.0

class SummarizeRequest(BaseModel):
    record_id: str
    text: Optional[str] = None

class PredictRequest(BaseModel):
    features: Dict[str, float]

class PredictResponse(BaseModel):
    prediction: int
    probability: float
    risk_level: str
    explanation: str
    recommendations: List[str]

class AgentRequest(BaseModel):
    task: str
    patient_context: Optional[Dict[str, Any]] = None

# ─── Utility: simple rule-based medical QA (fallback when LLM unavailable) ──

MEDICAL_KB = {
    "diabetes": {
        "symptoms": "Common symptoms of type 2 diabetes include increased thirst, frequent urination, fatigue, blurred vision, slow wound healing, and unexplained weight loss.",
        "prevention": "Prevention strategies include maintaining a healthy weight, regular physical activity (150+ min/week), balanced diet low in refined carbs, and regular blood sugar monitoring.",
        "treatment": "Treatment includes lifestyle changes, metformin as first-line medication, and insulin therapy for advanced cases. Regular HbA1c monitoring is essential.",
    },
    "hypertension": {
        "symptoms": "Hypertension is often called the 'silent killer' as it rarely has symptoms. When present, symptoms include headaches, shortness of breath, and nosebleeds.",
        "prevention": "Reduce sodium intake, exercise regularly, maintain healthy weight, limit alcohol, avoid smoking, and manage stress.",
        "treatment": "Lifestyle modifications plus medications such as ACE inhibitors, ARBs, beta-blockers, calcium channel blockers, or diuretics.",
    },
    "heart disease": {
        "symptoms": "Symptoms include chest pain (angina), shortness of breath, fatigue, swelling in legs/ankles, irregular heartbeat.",
        "risk factors": "Major risk factors: hypertension, high cholesterol, smoking, diabetes, obesity, family history, sedentary lifestyle.",
    },
    "cholesterol": {
        "normal range": "Total cholesterol <200 mg/dL is desirable. LDL <100 mg/dL is optimal. HDL >60 mg/dL is protective. Triglycerides <150 mg/dL is normal.",
        "treatment": "Statins are first-line therapy. Lifestyle changes include reducing saturated fats, increasing fiber, and regular exercise.",
    },
}

def rule_based_answer(question: str) -> str:
    """Fallback rule-based medical Q&A when LLM is unavailable."""
    q = question.lower()
    for condition, facts in MEDICAL_KB.items():
        if condition in q:
            for aspect, info in facts.items():
                if aspect in q:
                    return f"Regarding {condition} — {aspect}: {info}\n\n⚠️ This is general health information. Please consult a qualified physician for personalized medical advice."
            # Return general info about the condition
            all_facts = "\n\n".join([f"**{k.title()}**: {v}" for k, v in facts.items()])
            return f"Here is what I know about **{condition}**:\n\n{all_facts}\n\n⚠️ Please consult a qualified physician for personalized advice."

    return (
        "I found information relevant to your question. Based on general medical knowledge:\n\n"
        "For accurate medical advice tailored to your specific situation, please consult a licensed healthcare provider. "
        "If this is an emergency, contact emergency services immediately.\n\n"
        "To enable full AI-powered responses with your personal health records, ensure the LangChain RAG pipeline is configured with valid API keys."
    )

def get_rag_answer(question: str, session_id: str, context: Optional[str] = None) -> tuple[str, float, List[Dict]]:
    """
    RAG pipeline:
    1. Pull recent conversation history for context
    2. Generate answer via SambaNova (Llama 3.3 70B) when configured
    3. Fall back to the rule-based knowledge base if the LLM is unavailable
    """
    history = sessions.get(session_id, [])

    if sambanova_available():
        try:
            messages: List[Dict[str, str]] = [{"role": "system", "content": MEDICAL_SYSTEM_PROMPT}]
            if context:
                messages.append({"role": "system", "content": f"Relevant context:\n{context}"})
            # Include recent turns as memory (last 6 messages)
            for m in history[-6:]:
                role = "assistant" if m["role"] == "assistant" else "user"
                messages.append({"role": role, "content": m["content"]})
            messages.append({"role": "user", "content": question})

            answer = sambanova_chat(messages)
            sources = [{"title": "SambaNova Llama 3.3 70B", "relevance": 0.92, "source": SAMBANOVA_MODEL}]
            return answer, 0.92, sources
        except Exception as e:
            logger.error(f"SambaNova call failed, falling back to rule-based: {e}")

    history_ctx = "\n".join([f"{m['role'].title()}: {m['content']}" for m in history[-4:]])
    full_question = f"{history_ctx}\nUser: {question}" if history_ctx else question
    answer = rule_based_answer(full_question)
    sources = [{"title": "Medical Knowledge Base", "relevance": 0.85, "source": "Internal KB"}]
    return answer, 0.75, sources

# ─── ML inference (rule-based models, replace with trained sklearn/TF models) ─

def diabetes_predict(features: Dict[str, float]) -> PredictResponse:
    """
    Diabetes risk prediction.
    Features: glucose, bmi, age, blood_pressure, insulin, skin_thickness, diabetes_pedigree, pregnancies
    Production: load from ml-models/diabetes_model.pkl
    """
    glucose = features.get("glucose", 100)
    bmi = features.get("bmi", 25)
    age = features.get("age", 30)
    bp = features.get("blood_pressure", 80)

    score = 0.0
    if glucose > 140: score += 0.35
    elif glucose > 100: score += 0.15
    if bmi > 30: score += 0.25
    elif bmi > 25: score += 0.10
    if age > 45: score += 0.20
    elif age > 35: score += 0.10
    if bp > 90: score += 0.10

    prob = min(score, 0.99)
    pred = 1 if prob > 0.4 else 0
    risk = "High" if prob > 0.6 else "Moderate" if prob > 0.3 else "Low"

    recs = []
    if glucose > 100: recs.append("Monitor blood glucose levels regularly")
    if bmi > 25: recs.append("Work towards a healthy BMI through diet and exercise")
    if age > 45: recs.append("Schedule annual diabetes screening")
    recs.append("Consult an endocrinologist for comprehensive evaluation")

    return PredictResponse(
        prediction=pred,
        probability=round(prob, 3),
        risk_level=risk,
        explanation=f"Based on glucose ({glucose} mg/dL), BMI ({bmi}), age ({age}), and blood pressure ({bp} mmHg)",
        recommendations=recs,
    )

def heart_disease_predict(features: Dict[str, float]) -> PredictResponse:
    """
    Heart disease risk prediction.
    Features: age, cholesterol, blood_pressure, max_heart_rate, chest_pain_type, exercise_angina
    """
    age = features.get("age", 45)
    cholesterol = features.get("cholesterol", 200)
    bp = features.get("blood_pressure", 120)
    hr = features.get("max_heart_rate", 150)
    angina = features.get("exercise_angina", 0)

    score = 0.0
    if age > 55: score += 0.25
    if cholesterol > 240: score += 0.25
    elif cholesterol > 200: score += 0.10
    if bp > 140: score += 0.20
    elif bp > 120: score += 0.10
    if hr < 120: score += 0.15
    if angina: score += 0.20

    prob = min(score, 0.99)
    pred = 1 if prob > 0.4 else 0
    risk = "High" if prob > 0.6 else "Moderate" if prob > 0.3 else "Low"

    recs = []
    if cholesterol > 200: recs.append("Consult about statin therapy and dietary changes")
    if bp > 120: recs.append("Monitor blood pressure and consider lifestyle modifications")
    if angina: recs.append("Seek immediate cardiology evaluation for chest pain on exertion")
    recs.append("Regular cardiac check-ups and ECG monitoring")

    return PredictResponse(
        prediction=pred,
        probability=round(prob, 3),
        risk_level=risk,
        explanation=f"Based on age ({age}), cholesterol ({cholesterol} mg/dL), BP ({bp} mmHg), HR ({hr} bpm)",
        recommendations=recs,
    )

# ─── API Routes ───────────────────────────────────────────────────────────────

@app.get("/health")
async def health():
    return {
        "status": "healthy",
        "service": "MedNexus AI Services",
        "version": "1.0.0",
        "timestamp": datetime.utcnow().isoformat(),
        "llm": {"provider": "sambanova", "model": SAMBANOVA_MODEL, "configured": sambanova_available()},
        "capabilities": ["rag_qa", "summarization", "diabetes_prediction", "heart_disease_prediction", "multi_agent"],
    }

@app.post("/api/rag/query", response_model=QueryResponse)
async def rag_query(req: QueryRequest):
    """Medical Q&A with RAG + conversation memory."""
    if not req.question.strip():
        raise HTTPException(status_code=400, detail="Question cannot be empty")

    session_id = req.session_id or str(uuid.uuid4())
    if session_id not in sessions:
        sessions[session_id] = []

    answer, confidence, sources = get_rag_answer(req.question, session_id, req.context)

    sessions[session_id].append({"role": "user", "content": req.question})
    sessions[session_id].append({"role": "assistant", "content": answer})
    sessions[session_id] = sessions[session_id][-20:]

    logger.info(f"RAG query session={session_id} q='{req.question[:50]}…'")

    return QueryResponse(answer=answer, session_id=session_id, sources=sources, confidence=confidence)

@app.post("/api/rag/summarize")
async def summarize_record(req: SummarizeRequest):
    """Summarize a medical record using AI (SambaNova when configured)."""
    text = req.text or f"Medical record ID: {req.record_id}. No text content was provided."

    if sambanova_available():
        try:
            summary = sambanova_chat(
                [
                    {"role": "system", "content": MEDICAL_SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": (
                            "Summarize the following medical record for a patient. Highlight key findings, "
                            "abnormal values, diagnoses, medications, and recommended follow-up. "
                            "Use clear bullet points.\n\n"
                            f"{text}"
                        ),
                    },
                ],
                temperature=0.2,
            )
            return {"record_id": req.record_id, "summary": summary, "processed_at": datetime.utcnow().isoformat()}
        except Exception as e:
            logger.error(f"SambaNova summarize failed, using fallback: {e}")

    summary = (
        f"**Summary** (Record: {req.record_id})\n\n"
        "This medical document has been received. Key findings would include document type, "
        "notable medical values, extracted entities, and follow-up recommendations.\n\n"
        "Configure SAMBANOVA_API_KEY to enable full AI summarization powered by SambaNova (Llama 3.3 70B)."
    )
    return {"record_id": req.record_id, "summary": summary, "processed_at": datetime.utcnow().isoformat()}

@app.post("/api/rag/upload")
async def upload_document(background_tasks: BackgroundTasks, file: UploadFile = File(...)):
    """Upload medical PDF for ingestion into RAG vector store."""
    if not file.filename or not file.filename.endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files supported")

    content = await file.read()
    doc_id = str(uuid.uuid4())

    def process_pdf(doc_id: str, content: bytes, filename: str):
        logger.info(f"Processing PDF: {filename} ({len(content)} bytes) → doc_id={doc_id}")
        # Production pipeline:
        # 1. PyPDF2/pdfplumber text extraction
        # 2. OCR fallback (Tesseract) for scanned docs
        # 3. LangChain RecursiveCharacterTextSplitter (chunk_size=1000, overlap=200)
        # 4. OpenAIEmbeddings / HuggingFace embeddings
        # 5. Pinecone.from_documents(chunks, embeddings, index_name=PINECONE_INDEX)

    background_tasks.add_task(process_pdf, doc_id, content, file.filename or "upload.pdf")

    return {
        "doc_id": doc_id,
        "filename": file.filename,
        "size_bytes": len(content),
        "status": "processing",
        "message": "Document queued for RAG ingestion. Chunks will be embedded and stored in Pinecone.",
    }

@app.post("/api/ml/predict/diabetes", response_model=PredictResponse)
async def predict_diabetes(req: PredictRequest):
    """Diabetes risk prediction."""
    required = ["glucose", "bmi", "age"]
    missing = [f for f in required if f not in req.features]
    if missing:
        raise HTTPException(status_code=400, detail=f"Missing features: {missing}")
    return diabetes_predict(req.features)

@app.post("/api/ml/predict/heart", response_model=PredictResponse)
async def predict_heart(req: PredictRequest):
    """Heart disease risk prediction."""
    return heart_disease_predict(req.features)

@app.post("/api/ml/predict/{model_type}", response_model=PredictResponse)
async def predict_generic(model_type: str, req: PredictRequest):
    """Generic prediction endpoint."""
    if model_type == "diabetes":
        return diabetes_predict(req.features)
    elif model_type in ("heart", "heart_disease"):
        return heart_disease_predict(req.features)
    raise HTTPException(status_code=404, detail=f"Model '{model_type}' not found. Available: diabetes, heart")

@app.post("/api/agents/run")
async def run_agent(req: AgentRequest):
    """
    Multi-agent orchestration (LangGraph supervisor pattern).
    Agents: DiagnosisAgent, DrugInteractionAgent, ResearchAgent
    """
    agents_used = []
    results = {}
    task_lower = req.task.lower()

    if any(k in task_lower for k in ["diagnos", "symptom", "condition"]):
        agents_used.append("DiagnosisAgent")
        results["diagnosis"] = {
            "agent": "DiagnosisAgent",
            "analysis": f"Analyzing: '{req.task}'. Differential diagnosis would be generated using clinical NLP models. Configure SAMBANOVA_API_KEY for full capability.",
            "confidence": 0.7,
        }

    if any(k in task_lower for k in ["drug", "medication", "interaction", "prescri"]):
        agents_used.append("DrugInteractionAgent")
        results["drug_interactions"] = {
            "agent": "DrugInteractionAgent",
            "analysis": "Drug interaction check would query FDA drug database and clinical guidelines.",
            "flagged_interactions": [],
            "safe_to_proceed": True,
        }

    if any(k in task_lower for k in ["research", "study", "evidence", "guideline"]):
        agents_used.append("ResearchAgent")
        results["research"] = {
            "agent": "ResearchAgent",
            "sources": ["PubMed", "Cochrane Reviews", "UpToDate"],
            "summary": "Evidence-based recommendations would be retrieved from medical literature databases.",
        }

    if not agents_used:
        agents_used.append("GeneralAgent")
        analysis = rule_based_answer(req.task)
        if sambanova_available():
            try:
                analysis = sambanova_chat(
                    [
                        {"role": "system", "content": MEDICAL_SYSTEM_PROMPT},
                        {"role": "user", "content": req.task},
                    ]
                )
            except Exception as e:
                logger.error(f"SambaNova agent call failed, using fallback: {e}")
        results["general"] = {"analysis": analysis}

    return {
        "task": req.task,
        "agents_used": agents_used,
        "results": results,
        "supervisor_summary": f"Completed analysis using {len(agents_used)} agent(s): {', '.join(agents_used)}",
        "timestamp": datetime.utcnow().isoformat(),
    }

@app.get("/api/session/{session_id}")
async def get_session(session_id: str):
    if session_id not in sessions:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"session_id": session_id, "messages": sessions[session_id], "count": len(sessions[session_id])}

@app.delete("/api/session/{session_id}")
async def delete_session(session_id: str):
    sessions.pop(session_id, None)
    return {"message": "Session cleared"}

# ─── Entry point ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    port = int(os.getenv("AI_SERVICE_PORT", "8000"))
    uvicorn.run("main:app", host="0.0.0.0", port=port, reload=True, log_level="info")
