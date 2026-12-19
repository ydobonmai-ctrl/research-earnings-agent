#!/usr/bin/env bash
# 검증 API를 AWS Lambda(함수 URL)로 배포한다. 사전 조건: aws login(또는 aws configure) 완료.
set -euo pipefail
REGION=${REGION:-ap-southeast-2}
FN=${FN:-earnings-comment-verifier}
ROLE=${ROLE:-earnings-comment-verifier-role}
ORIGIN=${ORIGIN:-https://research-earnings-agent.vercel.app}
cd "$(dirname "$0")"
python build.py

if ! aws iam get-role --role-name "$ROLE" >/dev/null 2>&1; then
  aws iam create-role --role-name "$ROLE" --assume-role-policy-document \
    '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >/dev/null
  aws iam attach-role-policy --role-name "$ROLE" --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole
  sleep 10
fi
ROLE_ARN=$(aws iam get-role --role-name "$ROLE" --query Role.Arn --output text)

if aws lambda get-function --function-name "$FN" --region "$REGION" >/dev/null 2>&1; then
  aws lambda update-function-code --function-name "$FN" --zip-file fileb://dist.zip --region "$REGION" >/dev/null
else
  aws lambda create-function --function-name "$FN" --runtime python3.12 --handler handler.lambda_handler \
    --role "$ROLE_ARN" --zip-file fileb://dist.zip --timeout 10 --memory-size 256 --region "$REGION" >/dev/null
  aws lambda wait function-active --function-name "$FN" --region "$REGION"
  aws lambda create-function-url-config --function-name "$FN" --auth-type NONE --region "$REGION" \
    --cors "{\"AllowOrigins\":[\"$ORIGIN\",\"http://localhost:8530\"],\"AllowMethods\":[\"GET\",\"POST\"],\"AllowHeaders\":[\"content-type\"]}" >/dev/null
  aws lambda add-permission --function-name "$FN" --statement-id url-public --action lambda:InvokeFunctionUrl \
    --principal "*" --function-url-auth-type NONE --region "$REGION" >/dev/null
  aws lambda add-permission --function-name "$FN" --statement-id url-invoke --action lambda:InvokeFunction \
    --principal "*" --invoked-via-function-url --region "$REGION" >/dev/null 2>&1 || true
fi
aws lambda get-function-url-config --function-name "$FN" --region "$REGION" --query FunctionUrl --output text
