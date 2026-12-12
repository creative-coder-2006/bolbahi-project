FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 HF_HOME=/models HF_HUB_OFFLINE=0
WORKDIR /srv
# Same versions as the locally verified environment (transformers 4.x tokenises Indic scripts differently).
RUN pip install --no-cache-dir torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu \
 && pip install --no-cache-dir "transformers==5.27.1" fastapi "uvicorn[standard]" numpy pydantic
# Bake the open-weight models into the image (pulled once at build time).
RUN python -c "from transformers import AutoTokenizer, VitsModel; \
[ (AutoTokenizer.from_pretrained(m), VitsModel.from_pretrained(m)) for m in \
['facebook/mms-tts-kan','facebook/mms-tts-tel','facebook/mms-tts-tam','facebook/mms-tts-ben','facebook/mms-tts-guj',\
'facebook/mms-tts-mal','facebook/mms-tts-mar','facebook/mms-tts-ory','facebook/mms-tts-pan'] ]"
ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
COPY app.py .
EXPOSE 8001
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8001", "--workers", "1"]
