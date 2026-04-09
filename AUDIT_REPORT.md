# MCP Audit Report

- Endpoint: `http://8.153.64.29:2333/`
- Audited At (UTC): `2026-04-09T08:21:34.055Z`
- Protocol Version: `2024-11-05`

## Summary

- Total cases: **33**, Pass: **33**, Fail: **0**

## Bootstrap

- initialize: HTTP 200, latency 128ms
- initialized notification: HTTP 202, latency 109ms
- serverInfo: `{"name":"rmcp","version":"0.8.5"}`

## protocol

- [PASS] tools/list with valid session (status=200, 99ms)
  - details: `{"tools":["calc"],"latencyMs":98}`
- [PASS] initialize works without sessionId query param (status=200, 56ms)
  - details: `{"mcpSessionIdPresent":true,"latencyMs":56}`
- [PASS] tools/list works without query if Mcp-Session-Id is valid (status=200, 96ms)
  - details: `{"tools":["calc"],"latencyMs":96}`
- [PASS] tools/list works with mismatched query sessionId if Mcp-Session-Id is valid (status=200, 103ms)
  - details: `{"tools":["calc"],"latencyMs":103}`
- [PASS] missing sessionId query param (GET SSE) should be rejected (status=401, 48ms)
  - details: `{"body":"Unauthorized: Session ID is required","latencyMs":48}`
- [PASS] missing sessionId query param (POST) is rejected (401/406/422) (status=422, 52ms)
  - details: `{"body":"Unexpected message, expect initialize request","latencyMs":52}`
- [PASS] initialize without required Accept should be rejected (status=406, 53ms)
  - details: `{"body":"Not Acceptable: Client must accept both application/json and text/event-stream","latencyMs":53}`
- [PASS] call with invalid MCP session header should be rejected (status=401, 52ms)
  - details: `{"body":"Unauthorized: Session not found","latencyMs":52}`

## toolInputExtremes

- [PASS] x=0 (status=200, 107ms)
  - details: `{"x":0,"y":2.9872928952980655,"latencyMs":107}`
- [PASS] x=1 (status=200, 102ms)
  - details: `{"x":1,"y":3.024171175053101,"latencyMs":102}`
- [PASS] x=-1 (status=200, 103ms)
  - details: `{"x":-1,"y":2.950414603977413,"latencyMs":103}`
- [PASS] x=Number.MIN_VALUE (status=200, 108ms)
  - details: `{"x":5e-324,"y":2.9872928952980655,"latencyMs":108}`
- [PASS] x=-Number.MIN_VALUE (status=200, 92ms)
  - details: `{"x":-5e-324,"y":2.9872928952980655,"latencyMs":91}`
- [PASS] x=Number.MAX_VALUE (status=200, 99ms)
  - details: `{"x":1.7976931348623157e+308,"y":0,"latencyMs":99}`
- [PASS] x=-Number.MAX_VALUE (status=200, 101ms)
  - details: `{"x":-1.7976931348623157e+308,"y":0,"latencyMs":100}`
- [PASS] x=1.7976931348623157e308 (f64 max) (status=200, 108ms)
  - details: `{"x":1.7976931348623157e+308,"y":0,"latencyMs":108}`
- [PASS] x=-1.7976931348623157e308 (f64 min) (status=200, 106ms)
  - details: `{"x":-1.7976931348623157e+308,"y":0,"latencyMs":106}`
- [PASS] x=Number.EPSILON (status=200, 104ms)
  - details: `{"x":2.220446049250313e-16,"y":2.9872928952980655,"latencyMs":104}`
- [PASS] x repeated determinism check (status=200, 190ms)
  - details: `{"x":42.42,"y1":4.397070440388003,"y2":4.397070440388003,"equal":true}`
- [PASS] x as string should fail schema (status=200, 86ms)
  - details: `{"responseError":{"code":-32602,"message":"failed to deserialize parameters: invalid type: string \"1\", expected f64"},"result":null}`
- [PASS] x missing should fail schema (status=200, 103ms)
  - details: `{"responseError":{"code":-32602,"message":"failed to deserialize parameters: missing field `x`"},"result":null}`
- [PASS] x=null should fail schema (status=200, 97ms)
  - details: `{"responseError":{"code":-32602,"message":"failed to deserialize parameters: invalid type: null, expected f64"},"result":null}`
- [PASS] x={} should fail schema (status=200, 113ms)
  - details: `{"responseError":{"code":-32602,"message":"failed to deserialize parameters: invalid type: map, expected f64"},"result":null}`
- [PASS] x=[] should fail schema (status=200, 93ms)
  - details: `{"responseError":{"code":-32602,"message":"failed to deserialize parameters: invalid type: sequence, expected f64"},"result":null}`
- [PASS] x=1e309 (JSON token) should fail (status=415, 52ms)
  - details: `{"responseError":{"code":"HTTP_415","message":"fail to deserialize request body number out of range at line 1 column 96"},"body":"fail to deserialize request body number out of range at line 1 column 96"}`
- [PASS] x=1.7976931348623158e308 should fail range check (status=415, 52ms)
  - details: `{"responseError":{"code":"HTTP_415","message":"fail to deserialize request body number out of range at line 1 column 113"},"body":"fail to deserialize request body number out of range at line 1 column 113"}`
- [PASS] x=-1.7976931348623158e308 should fail range check (status=415, 58ms)
  - details: `{"responseError":{"code":"HTTP_415","message":"fail to deserialize request body number out of range at line 1 column 114"},"body":"fail to deserialize request body number out of range at line 1 column 114"}`
- [PASS] x=NaN token should fail invalid JSON (status=415, 47ms)
  - details: `{"responseError":{"code":"HTTP_415","message":"fail to deserialize request body expected value at line 1 column 91"},"body":"fail to deserialize request body expected value at line 1 column 91"}`

## malformedRequests

- [PASS] unknown tool name (status=200, 98ms)
  - details: `{"responseError":{"code":-32602,"message":"tool not found"},"body":"data: {\"jsonrpc\":\"2.0\",\"id\":3182,\"error\":{\"code\":-32602,\"message\":\"tool not found\"}}\nid: 0/20\n\n"}`
- [PASS] unknown method (status=415, 52ms)
  - details: `{"responseError":{"code":"HTTP_415","message":"fail to deserialize request body data did not match any variant of untagged enum JsonRpcMessage"},"body":"fail to deserialize request body data did not match any variant of untagged enum JsonRpcMessage"}`
- [PASS] invalid jsonrpc version (status=415, 53ms)
  - details: `{"responseError":{"code":"HTTP_415","message":"fail to deserialize request body data did not match any variant of untagged enum JsonRpcMessage"},"body":"fail to deserialize request body data did not match any variant of untagged enum JsonRpcMessage"}`
- [PASS] malformed JSON body (status=415, 52ms)
  - details: `{"responseError":{"code":"HTTP_415","message":"fail to deserialize request body key must be a string at line 1 column 2"},"body":"fail to deserialize request body key must be a string at line 1 column 2"}`

## concurrency

- [PASS] 20 concurrent valid calc calls (status=200, 168ms)
  - details: `{"total":20,"failed":0,"p50Ms":161,"p95Ms":168}`

## Notes

- This is a black-box audit from client side only; no server source code was inspected.
- Findings can vary if upstream server implementation or network path changes.
