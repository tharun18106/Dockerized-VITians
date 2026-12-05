from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_ROOT = PROJECT_ROOT / "data"
RAW_ROOT = DATA_ROOT / "raw"
PROCESSED_ROOT = DATA_ROOT / "processed"
REPORTS_ROOT = PROJECT_ROOT / "backend" / "reports"
MODELS_ROOT = PROJECT_ROOT / "backend" / "models"
MODEL_PATH = MODELS_ROOT / "nab_cpu_isolation_forest.joblib"
MODEL_METADATA_PATH = MODELS_ROOT / "nab_cpu_isolation_forest.json"

NAB_COMMIT = "ea702d75cc2258d9d7dd35ca8e5e2539d71f3140"
NAB_RAW_BASE = f"https://raw.githubusercontent.com/numenta/NAB/{NAB_COMMIT}"
NAB_DATASETS = (
    {
        "id": "nab_aws_ec2_cpu_5f5533",
        "relative_path": "data/realAWSCloudwatch/ec2_cpu_utilization_5f5533.csv",
        "description": "AWS EC2 CPU utilization, sampled at five-minute intervals.",
        "use": "primary_model_train_and_evaluation",
        "mapping": "value is CPU utilization percent and maps to cpu_percent.",
    },
    {
        "id": "nab_aws_ec2_network_in_5abac7",
        "relative_path": "data/realAWSCloudwatch/ec2_network_in_5abac7.csv",
        "description": "AWS EC2 network bytes received per observation interval.",
        "use": "inspection_only",
        "mapping": "value is network ingress bytes per interval; no Sentinel feature has the same units.",
    },
    {
        "id": "nab_aws_elb_request_count_8c0756",
        "relative_path": "data/realAWSCloudwatch/elb_request_count_8c0756.csv",
        "description": "AWS ELB request count per observation interval.",
        "use": "inspection_only",
        "mapping": "value is requests per interval, not requests_per_second; kept as a separate series.",
    },
)
NAB_LABELS_URL = f"{NAB_RAW_BASE}/labels/combined_windows.json"
NAB_LICENSE_URL = f"{NAB_RAW_BASE}/LICENSE.txt"
