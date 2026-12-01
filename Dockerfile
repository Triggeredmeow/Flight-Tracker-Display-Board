FROM python:3.12-slim
WORKDIR /app
COPY flight_tracker.py .
# TRUST_PROXY=1: read the visitor's real IP from the host's proxy (for rate limiting)
# Set LAT / LON / RADIUS in your host's environment settings to change the default view.
ENV PORT=8080 TRUST_PROXY=1
EXPOSE 8080
CMD ["python", "-u", "flight_tracker.py"]
