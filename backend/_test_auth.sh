#!/bin/bash
BASE="http://127.0.0.1:8000/api/v1"
echo "===== AUTH TESTS ====="

echo "--- Register (valid user) ---"
REG=$(curl -s -w "\nHTTP:%{http_code}" -X POST "$BASE/auth/register" -H "Content-Type: application/json" -d '{"email":"testuser@example.com","full_name":"Test User","password":"Password123","role":"patient"}')
echo "$REG"

echo "--- Register (duplicate email - should fail) ---"
curl -s -w "\nHTTP:%{http_code}\n" -X POST "$BASE/auth/register" -H "Content-Type: application/json" -d '{"email":"testuser@example.com","full_name":"Test User","password":"Password123","role":"patient"}'

echo "--- Register (short password - should fail validation) ---"
curl -s -w "\nHTTP:%{http_code}\n" -X POST "$BASE/auth/register" -H "Content-Type: application/json" -d '{"email":"short@example.com","full_name":"Short","password":"abc","role":"patient"}'

echo "--- Register (invalid email - should fail validation) ---"
curl -s -w "\nHTTP:%{http_code}\n" -X POST "$BASE/auth/register" -H "Content-Type: application/json" -d '{"email":"notanemail","full_name":"Bad","password":"Password123","role":"patient"}'

echo "--- Register (missing fields - should fail validation) ---"
curl -s -w "\nHTTP:%{http_code}\n" -X POST "$BASE/auth/register" -H "Content-Type: application/json" -d '{"email":"incomplete@example.com"}'

