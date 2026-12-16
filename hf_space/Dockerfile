# Hugging Face Space for the AFISE dashboard (copy this file into the Space).
# The Space keeps only this file and its README: at start it clones the public GitHub repo,
# and start.sh pulls new code and data every 15 minutes, so the Space never needs updating.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir pandas==3.0.5 requests==2.34.2 streamlit==1.68.0
RUN useradd -m -u 1000 user
USER user
WORKDIR /home/user
ENV REPO=https://github.com/krameshuno/bsu-enrollment-dashboard
EXPOSE 7860
CMD ["bash", "-c", "git clone --depth 1 \"$REPO\" app && exec bash app/hf_space/start.sh"]
