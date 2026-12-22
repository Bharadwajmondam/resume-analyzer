#!/usr/bin/env bash
# =============================================================================
# Resume Analyzer - AWS Resource Provisioning Script (DynamoDB + SNS)
# Run with an AWS CLI session that has permission to create tables and SNS topics.
# =============================================================================
set -euo pipefail

REGION="${AWS_REGION:-us-east-1}"
JOBS_TABLE="${DYNAMODB_JOBS_TABLE:-resume-analyzer-jobs}"
CANDIDATES_TABLE="${DYNAMODB_CANDIDATES_TABLE:-resume-analyzer-candidates}"
NOTIFICATIONS_TABLE="${DYNAMODB_NOTIFICATIONS_TABLE:-resume-analyzer-notifications}"
GSI_NAME="${CANDIDATES_GSI_NAME:-CandidateIdIndex}"
SNS_TOPIC_NAME="${SNS_TOPIC_NAME:-resume-analyzer-alerts}"

echo "Provisioning DynamoDB tables in region: ${REGION}..."

aws dynamodb create-table \
  --region "${REGION}" \
  --table-name "${JOBS_TABLE}" \
  --attribute-definitions AttributeName=job_id,AttributeType=S \
  --key-schema AttributeName=job_id,KeyType=HASH \
  --billing-mode PAY_PER_REQUEST

aws dynamodb create-table \
  --region "${REGION}" \
  --table-name "${CANDIDATES_TABLE}" \
  --attribute-definitions \
    AttributeName=job_id,AttributeType=S \
    AttributeName=candidate_id,AttributeType=S \
  --key-schema \
    AttributeName=job_id,KeyType=HASH \
    AttributeName=candidate_id,KeyType=RANGE \
  --global-secondary-indexes "[{
    \"IndexName\": \"${GSI_NAME}\",
    \"KeySchema\": [{\"AttributeName\": \"candidate_id\", \"KeyType\": \"HASH\"}],
    \"Projection\": {\"ProjectionType\": \"ALL\"}
  }]" \
  --billing-mode PAY_PER_REQUEST

aws dynamodb create-table \
  --region "${REGION}" \
  --table-name "${NOTIFICATIONS_TABLE}" \
  --attribute-definitions \
    AttributeName=event_id,AttributeType=S \
    AttributeName=created_at,AttributeType=S \
  --key-schema \
    AttributeName=event_id,KeyType=HASH \
    AttributeName=created_at,KeyType=RANGE \
  --billing-mode PAY_PER_REQUEST

echo "Creating Amazon SNS topic: ${SNS_TOPIC_NAME}..."
TOPIC_ARN=$(aws sns create-topic \
  --region "${REGION}" \
  --name "${SNS_TOPIC_NAME}" \
  --query 'TopicArn' \
  --output text)

echo ""
echo "Resources created successfully!"
echo "Set these non-secret environment variables on your EC2 instance:"
echo "  APP_MODE=aws"
echo "  AWS_REGION=${REGION}"
echo "  DYNAMODB_JOBS_TABLE=${JOBS_TABLE}"
echo "  DYNAMODB_CANDIDATES_TABLE=${CANDIDATES_TABLE}"
echo "  DYNAMODB_NOTIFICATIONS_TABLE=${NOTIFICATIONS_TABLE}"
echo "  CANDIDATES_GSI_NAME=${GSI_NAME}"
echo "  SNS_TOPIC_ARN=${TOPIC_ARN}"
echo ""
echo "Next: subscribe your hiring team email to SNS:"
echo "  aws sns subscribe --region ${REGION} --topic-arn ${TOPIC_ARN} --protocol email --notification-endpoint you@example.com"
