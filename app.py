import os
import re
import unicodedata
from datetime import datetime
import yt_dlp
from fpdf import FPDF
import streamlit as st
import google.generativeai as genai
from youtube_transcript_api import YouTubeTranscriptApi, TranscriptsDisabled, NoTranscriptFound
from io import BytesIO

# ------------------- PAGE CONFIG ------------------- #
st.set_page_config(page_title="Smart Study Notes Generator", page_icon="📚", layout="wide")

st.markdown(
    """
    <style>
    .main-header {
        font-size: 2.5rem;
        font-weight: bold;
        color: var(--text-color);
        text-align: center;
        margin-bottom: 2rem;
    }
    .section-header {
        font-size: 1.5rem;
        font-weight: 600;
        color: var(--text-color);
        margin-top: 2rem;
        margin-bottom: 1rem;
    }
    .success-box {
        background-color: rgba(100, 200, 100, 0.1);
        padding: 1rem;
        border-radius: 0.5rem;
        border-left: 4px solid #22c55e;
        margin: 1rem 0;
        color: var(--text-color);
    }
    </style>
    """,
    unsafe_allow_html=True
)

st.markdown('<h1 class="main-header">📚 Smart Study Notes Generator</h1>', unsafe_allow_html=True)

# ------------------- UTILITY FUNCTIONS ------------------- #
def normalize_text(text):
    replacements = {
        "“": '"', "”": '"', "‘": "'", "’": "'", "–": "-", "—": "-", "•": "-", "…": "...",
        "*": "", "#": ""
    }
    for old, new in replacements.items():
        text = text.replace(old, new)
    return unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode('ascii')


def extract_video_id(url):
    """Extracts the YouTube video ID from URL or returns None if invalid."""
    pattern = r"(?:v=|\/)([0-9A-Za-z_-]{11})"
    match = re.search(pattern, url)
    if match:
        return match.group(1)
    else:
        return None

def get_youtube_data(video_id, gemini_model=None):
    video_url = f"https://www.youtube.com/watch?v={video_id}"
    title = "Untitled Video"
    try:
        transcript_data = YouTubeTranscriptApi.get_transcript(video_id, languages=['en'])
        transcript = " ".join([t['text'] for t in transcript_data])
        return transcript, title
    except (TranscriptsDisabled, NoTranscriptFound, Exception):
        pass
    try:
        ydl_opts = {"quiet": True, "skip_download": True}
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(video_url, download=False)
            title = info.get("title", "Untitled Video")
            description_text = info.get("description", "")
            transcript = description_text if description_text else ""
            return transcript, title
    except Exception:
        return "", title

def chunk_text(text, max_words=300):
    words = text.split()
    for i in range(0, len(words), max_words):
        yield " ".join(words[i:i+max_words])

# ------------------- SUMMARIZATION ------------------- #
def generate_summaries(transcript, gemini_model):
    if not transcript.strip() and gemini_model:
        response = gemini_model.generate_content(
            "Summarize this YouTube video into structured exam-ready study notes: "
            "https://www.youtube.com/watch?v=" + st.session_state.video_id
        )
        return [response.text]

    chapters = list(chunk_text(transcript, max_words=300))
    study_notes = []
    progress = st.progress(0)
    for i, chapter in enumerate(chapters, 1):
        try:
            if gemini_model:
                response = gemini_model.generate_content(
                    f"Generate structured, exam-ready study notes:\n\n"
                    f"- Topic\n- Main Points (bulleted)\n- Key Terms/Definitions\n- Examples/Illustrations\n\nContent:\n{chapter}"
                )
                summary = response.text if response and response.text else "⚠ No content generated."
            else:
                summary = chapter
            study_notes.append(f"Chapter {i}:\n{summary}")
        except Exception as e:
            study_notes.append(f"Chapter {i}: ❌ Error — {str(e)}")
        progress.progress(i / len(chapters))
    return study_notes

# ------------------- QUIZ PARSER ------------------- #
def parse_mcqs(text):
    """Parses Gemini's MCQ block into a list of question dicts."""
    questions = []
    blocks = re.split(r"\n(?=Q:)", text.strip())  # split by lines starting with Q:
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines or not lines[0].startswith("Q:"):
            continue
        question_text = lines[0]
        options = [line for line in lines if re.match(r"^[a-d]\)", line)]
        correct_line = next((line for line in lines if line.startswith("Correct answer:")), None)
        correct_answer = correct_line.split(":")[-1].strip() if correct_line else None
        questions.append({
            "question": question_text,
            "options": options,
            "correct": correct_answer
        })
    return questions

def generate_questions_from_notes(study_notes, gemini_model=None):
    all_questions = []
    num_q = st.session_state.get("num_questions", 5)
    progress = st.progress(0)

    for i, note in enumerate(study_notes):
        try:
            if gemini_model:
                response = gemini_model.generate_content(
                    f"""
Generate {num_q} multiple choice questions (MCQs) from the study material below.

⚠ Use EXACTLY this format for each question:
Q: <question text>
a) <option 1>
b) <option 2>
c) <option 3>
d) <option 4>
Correct answer: <a/b/c/d>

Study Material:
{note}
"""
                )
                parsed_questions = parse_mcqs(response.text if response and response.text else "")
                all_questions.extend(parsed_questions)
            else:
                st.warning("⚠ Gemini model not available for question generation.")
        except Exception as e:
            st.error(f"❌ Error — {str(e)}")
        progress.progress((i + 1) / len(study_notes))
    return all_questions

# ------------------- PDF EXPORT ------------------- #
def create_pdf(title, study_notes):
    class BorderedPDF(FPDF):
        def header(self):
            self.set_draw_color(17, 63, 103)  # Deep navy blue border
            self.set_line_width(1.0)          
            self.rect(5.0, 5.0, 200.0, 287.0)  

        def footer(self):
            self.set_y(-15)
            self.set_font("Times", 'I', 10)
            self.set_text_color(128, 128, 128)
            self.cell(0, 10, f"Page {self.page_no()}", 0, 0, "C")

    pdf = BorderedPDF()
    pdf.add_page()

    # Cover Page
    pdf.set_font("Times", 'B', 22)
    pdf.set_text_color(0, 128, 157)  
    pdf.cell(0, 20, "Smart Study Notes", ln=True, align="C")
    pdf.ln(10)
    pdf.set_font("Times", 'I', 16)
    pdf.set_text_color(50, 50, 50)
    pdf.cell(0, 10, f"Subject: {normalize_text(title)}", ln=True, align="C")
    pdf.cell(0, 10, f"Generated on: {datetime.now().strftime('%d %B %Y')}", ln=True, align="C")
    pdf.ln(20)

    # Study Notes Section
    pdf.set_font("Times", 'B', 16)
    pdf.set_text_color(0, 128, 0) 
    pdf.cell(0, 12, "--- Study Notes ---", ln=True, align='C')
    pdf.ln(6)

    for note in study_notes:
        lines = normalize_text(note).splitlines()
        for line in lines:
            stripped = line.strip()
            # Topic
            if stripped.startswith("Topic:"):
                pdf.set_font("Times", 'B', 14)
                pdf.set_text_color(0, 51, 102)
                pdf.multi_cell(0, 8, stripped)
            # Section Headers
            elif any(stripped.startswith(h) for h in ["Main Points", "Key Terms", "Examples", "Illustrations"]):
                pdf.set_font("Times", 'B', 13)
                pdf.set_text_color(150, 0, 0)
                pdf.multi_cell(0, 8, stripped)
            # Subpoints (double dash, indentation, or sub-bullets)
            elif re.match(r"^\s*[-*•]{2,}\s+", line) or line.startswith("   -"):
                pdf.set_font("Times", '', 12)
                pdf.set_text_color(0, 0, 200)  # Blue for subpoints
                pdf.multi_cell(0, 8, stripped)
            # Bullet points
            elif re.match(r"^[-*•]\s+", stripped):
                pdf.set_font("Times", 'B', 12)
                pdf.set_text_color(0, 102, 51)  
                pdf.multi_cell(0, 8, stripped)
            # Numbered list
            elif re.match(r"^\d+\.", stripped):
                pdf.set_font("Times", 'B', 12)
                pdf.set_text_color(0, 102, 102)
                pdf.multi_cell(0, 8, stripped)
            # Normal text
            else:
                pdf.set_font("Times", '', 12)
                pdf.set_text_color(0, 0, 0)
                pdf.multi_cell(0, 8, stripped)

        pdf.ln(4)

    # Quiz Questions Section
    if "quiz_questions" in st.session_state:
        pdf.add_page()
        pdf.set_font("Times", 'B', 16)
        pdf.set_text_color(150, 0, 0)
        pdf.cell(0, 12, "--- Quiz Questions ---", ln=True, align='C')
        pdf.ln(6)

        for q in st.session_state.quiz_questions:
            pdf.set_font("Times", 'B', 12)
            pdf.set_text_color(0, 0, 0)
            pdf.multi_cell(0, 8, normalize_text(q['question']))
            pdf.set_font("Times", '', 12)
            for opt in q['options']:
                pdf.multi_cell(0, 8, normalize_text(opt))
            pdf.set_text_color(0, 128, 0)
            pdf.multi_cell(0, 8, f"Correct answer: {q['correct']}")
            pdf.ln(5)

    pdf_bytes = BytesIO()
    pdf_bytes.write(pdf.output(dest="S").encode("latin-1"))
    pdf_bytes.seek(0)
    return pdf_bytes

# ------------------- MAIN APP ------------------- #
def main():
    with st.sidebar:
        st.markdown('<h2 class="section-header">Configuration</h2>', unsafe_allow_html=True)
        api_key = st.text_input("🔑 Enter Google API Key", type="password")
        num_questions = st.selectbox("🧮 Questions per chapter", [3, 5, 10], index=1)
        st.session_state.num_questions = num_questions

        gemini_model = None
        if api_key:
            try:
                genai.configure(api_key=api_key)
                gemini_model = genai.GenerativeModel("models/gemini-1.5-flash")
                st.success("✅ Gemini API Key Configured")
            except Exception:
                st.error("❌ Invalid API Key")

    st.markdown('<h2 class="section-header">YouTube Video Link</h2>', unsafe_allow_html=True)
    video_url = st.text_input("📎 Paste the YouTube video link")

    if st.button("🎬 Generate Study Notes", use_container_width=True):
        if not video_url.strip():
            st.error("Please enter a valid YouTube URL.")
        else:
            video_id = extract_video_id(video_url)
            if not video_id:
                st.error("Invalid YouTube URL. Please enter a correct link.")
                return

            with st.spinner("⏳ Extracting and processing video content..."):
                st.session_state.video_id = video_id
                transcript, title = get_youtube_data(video_id, gemini_model)
                if not transcript.strip():
                    st.warning("⚠ Could not extract transcript or description for this video.")
                st.session_state.study_notes = generate_summaries(transcript, gemini_model)
                st.session_state.video_title = title

    if "study_notes" in st.session_state:
        st.markdown('<h2 class="section-header">📌 Study Notes Preview</h2>', unsafe_allow_html=True)
        for note in st.session_state.study_notes:
            st.markdown(f'<div class="success-box">{note}</div>', unsafe_allow_html=True)

        if st.button("🧠 Generate Quiz Questions from Notes", use_container_width=True):
            with st.spinner("🔍 Creating quiz questions..."):
                gemini_model = None
                if "api_key" in locals() and api_key:
                    try:
                        gemini_model = genai.GenerativeModel("models/gemini-1.5-flash")
                    except Exception:
                        gemini_model = None
                st.session_state.quiz_questions = generate_questions_from_notes(st.session_state.study_notes, gemini_model)

    if "quiz_questions" in st.session_state:
        st.markdown('<h2 class="section-header">📝 Quiz Questions</h2>', unsafe_allow_html=True)
        st.session_state.user_answers = {}

        with st.form("quiz_form"):
            for idx, q in enumerate(st.session_state.quiz_questions):
                st.markdown(f"{q['question']}")
                selected = st.radio(
                    f"Choose an answer for Q{idx+1}:",
                    q['options'],
                    index=None,
                    key=f"q{idx}"
                )
                st.session_state.user_answers[idx] = {"selected": selected, "correct": q['correct']}
                st.markdown("---")

            submitted = st.form_submit_button("Submit Quiz")
            if submitted:
                st.markdown("## 📊 Quiz Results")
                score = 0
                for idx, ans in st.session_state.user_answers.items():
                    correct = ans['correct']
                    selected = ans.get('selected')
                    if selected and correct and selected.lower().startswith(correct.lower()):
                        st.success(f"Q{idx+1}: ✅ Correct ({selected})")
                        score += 1
                    else:
                        st.error(f"Q{idx+1}: ❌ Incorrect. Correct answer: {correct}")
                st.info(f"Your Score: {score}/{len(st.session_state.user_answers)}")

    if "study_notes" in st.session_state:
        pdf_file = create_pdf(st.session_state.video_title, st.session_state.study_notes)
        st.download_button("⬇ Download PDF", data=pdf_file, file_name="study_notes_with_quiz.pdf", mime="application/pdf")

if __name__ == "__main__":
    main()
