# LlamaStack-TOOLS

FastAPI gateway for a Llama Stack-compatible OpenAI endpoint. It provides model discovery and an OpenShift/Red Hat OpenShift DevOps agent with constrained inspection and restart operations.

## Features

- Connects to Llama Stack through the OpenAI Python SDK.
- Lists models available through the configured Llama Stack endpoint.
- Uses function calling for constrained OpenShift operations.
- Supports `get`, `describe`, pod `logs`, pod restarts, and workload rollouts.
- Limits pod logs to the latest 100 lines and truncates large command output.
- Includes an OpenShift CLI binary in the container image.
- Protects the OpenShift Route, browser UI, and API with the OpenShift OAuth proxy.

## Available resources and operations

The `/devops` tool supports:

| Operation | Resources | Notes |
|---|---|---|
| `get` | `pods`, `deployments`, `statefulsets`, `daemonsets`, `services`, `routes`, `events`, `namespaces` | Supports a namespace or `all_namespaces=true` for namespaced resources |
| `describe` | `pods`, `deployments`, `statefulsets`, `daemonsets`, `services`, `routes`, `events`, `namespaces` | Requires a resource name |
| `logs` | `pods` | Requires a pod name; supports an optional container name |
| `restart` | `pods` | Requires a pod name and namespace; deletes the pod so its controller can recreate it |
| `restart` | `deployments`, `statefulsets`, `daemonsets` | Requires a workload name and namespace; runs `oc rollout restart` |

Unmanaged pods are not recreated after deletion. The API does not expose arbitrary shell commands or other resource mutations.

## API

Interactive API documentation is available at `http://localhost:8001/docs`.

The browser front end is available at `http://localhost:8001/`. Choose **DevOps agent**
to use the OpenShift tools or **Chat only** to discuss the conversation without tool calls.
Each agent reply also has an **Ask about this response** action that follows up in Chat only
mode with recent chat history and the selected response.

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | Reports service status and configured Llama Stack base URL |
| `GET` | `/models` | Lists available Qwen3-4B model IDs only |
| `POST` | `/chat` | Generates a response from the prompt and optional chat history without tools |
| `POST` | `/devops` | Sends a prompt to the model and executes supported OpenShift operations; returns the agent response and each executed `oc` command with its output |

Qwen3-4B is the only model exposed by the UI and supported by the chat endpoints. Other model IDs sent to `/chat` or `/devops` are rejected.

### Request example

```json
{
  "prompt": "List all pods in the my-project namespace",
  "model": "qwen3-4b"
}
```

```bash
curl -X POST "http://localhost:8001/devops" \
  -H "Content-Type: application/json" \
  -d '{
    "prompt": "List all pods in the my-project namespace",
    "model": "qwen3-4b"
  }'
```

## Configuration

| Variable | Default | Description |
|---|---|---|
| `LLAMA_STACK_BASE_URL` | `http://localhost:8321/v1` | OpenAI-compatible Llama Stack API base URL |
| `LLAMA_STACK_API_KEY` | `fake` | API key passed to the OpenAI client |
| `LLAMA_STACK_TIMEOUT_SECONDS` | `300` | HTTP and `oc` command timeout |
| `PORT` | `8001` | Uvicorn listening port |
| `UVICORN_RELOAD` | `false` | Enables Uvicorn reload mode |
| `KUBECONFIG` | _none_ | Path to a kubeconfig when running outside an OpenShift pod |

## Run locally

### Python

Python 3.12 is recommended.

```bash
python -m venv .venv
```

Activate the environment:

**Linux/macOS**

```bash
source .venv/bin/activate
```

**Windows PowerShell**

```powershell
.venv\Scripts\Activate.ps1
```

Install dependencies and start the API:

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m uvicorn app:app --host 0.0.0.0 --port 8001
```

Set the Llama Stack URL for a service running outside the local process:

**Linux/macOS**

```bash
export LLAMA_STACK_BASE_URL=http://localhost:8321/v1
python -m uvicorn app:app --host 0.0.0.0 --port 8001
```

**Windows PowerShell**

```powershell
$env:LLAMA_STACK_BASE_URL="http://localhost:8321/v1"
python -m uvicorn app:app --host 0.0.0.0 --port 8001
```

To inspect OpenShift resources outside a cluster, install `oc` and provide a valid kubeconfig through `KUBECONFIG`.

### Docker

Build the image:

```bash
docker build -t llama-rag-mcp:latest .
```

Rebuild and redeploy the image after changing dependencies so the running
container uses the updated OpenAI SDK.

Run it with a local Llama Stack service:

**Linux**

```bash
docker run --rm -p 8001:8001 \
  -e LLAMA_STACK_BASE_URL=http://host.docker.internal:8321/v1 \
  llama-rag-mcp:latest
```

**macOS/Windows**

```bash
docker run --rm -p 8001:8001 \
  -e LLAMA_STACK_BASE_URL=http://host.docker.internal:8321/v1 \
  llama-rag-mcp:latest
```

Verify the service:

```bash
curl http://localhost:8001/health
curl http://localhost:8001/models
```

## OpenShift deployment

The repository includes Kubernetes/OpenShift manifests under [`k8s/`](k8s/):

- `ogx-app.yaml` deploys the OGX/Llama Stack distribution and persistent storage.
- `llama-proxy-app.yaml` deploys this API, an OAuth proxy, an in-cluster kubeconfig, RBAC, and an authenticated Route.
- `vllm-*.yaml` provide example vLLM runtime and InferenceService resources.
- `llmd-router.yaml` provides an optional LiteLLM router with request and response masking.
- `kserve.yaml` contains the KServe installation manifest.

Update the image and namespace values in `llama-proxy-app.yaml` before deploying. For example:

```bash
# Log in to your OpenShift cluster
oc login

# Build and push the application image to the in-cluster registry
docker build -t llama-rag-mcp:latest .
docker tag llama-rag-mcp:latest \
  default-route-openshift-image-registry.apps-crc.testing/my-project/llama-rag-mcp:latest
docker push default-route-openshift-image-registry.apps-crc.testing/my-project/llama-rag-mcp:latest

# Create the OAuth cookie secret once; keep it stable across redeployments
oc -n my-project create secret generic llama-proxy-oauth-cookie \
  --from-literal=cookie-secret="$(openssl rand -base64 32)"

# Deploy the gateway
oc -n my-project apply -f k8s/llama-proxy-app.yaml

# Deploy the Llama Stack service
oc -n my-project apply -f k8s/ogx-app.yaml
```

The deployed pod uses its service account kubeconfig and the cluster role in `llama-proxy-app.yaml`.
The route redirects unauthenticated users through OpenShift OAuth and only admits users who
have permission to create cluster role bindings (cluster-admin-equivalent access). The OAuth
proxy protects the browser UI and all API paths. A NetworkPolicy allows ingress only from the
`openshift-ingress` namespace to the proxy port, preventing direct access to the app container.
If your cluster uses a different ingress-controller namespace, update the NetworkPolicy selector.

API clients can authenticate with an OpenShift bearer token. The token must belong to a user
who passes the same cluster-admin-equivalent authorization check:

```bash
API_HOST=$(oc -n my-project get route llama-proxy-route -o jsonpath='{.spec.host}')
TOKEN=$(oc whoami -t)
curl -X POST "https://${API_HOST}/devops" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"model":"qwen3-4b","prompt":"List pods in my-project"}'
unset TOKEN
```

The bearer token authenticates and authorizes the API caller at the OAuth proxy; it is not
forwarded to the application. OpenShift commands continue to run with the app's service-account
permissions, so treat the token-protected API as access to that service account's capabilities.

## Security and logging

The DevOps agent allows only:

- `get`, `describe`, pod `logs`, named pod deletion for controller recreation, and named workload rollout restarts
- Pods, deployments, StatefulSets, DaemonSets, services, routes, events, and namespaces
- Pod log output limited to the latest 100 lines
- Output truncated to 6,000 characters

The `ClusterRole` in `k8s/llama-proxy-app.yaml` grants pod deletion and workload patch permissions cluster-wide, in addition to its existing read permissions. Review this scope before applying the manifest. Restart actions should only be issued when explicitly requested.

The OAuth proxy service account also needs `create` on TokenReviews and SubjectAccessReviews
to validate delegated bearer tokens and apply the configured access check. The proxy only admits
users with cluster-admin-equivalent permission because the backend can perform cluster-wide
restarts. Store the generated cookie secret securely and do not replace it during routine
redeployments. The Route uses re-encrypt TLS with an OpenShift service-serving certificate.

The `/devops` endpoint logs full request and response payloads at `INFO` level. Because prompts and cluster output can contain sensitive information, restrict access to application logs and use appropriate OpenShift log retention and access controls.
