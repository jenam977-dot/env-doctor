import os
db = os.environ["DATABASE_URL"]
key = os.getenv("API_KEY")
region = os.environ.get("AWS_REGION")
