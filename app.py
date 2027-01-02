import json
import logging
import logging.config
import os
import re
import subprocess
from typing import List, Literal, Optional

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from openai import OpenAI
from pydantic import BaseModel, Field
import uvicorn


logging.config.dictConfig({
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "timestamped": {
            "format": "%(asctime)s %(levelname)s: %(message)s",
            "datefmt": "%Y-%m-%dT%H:%M:%S%z",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "timestamped",
            "stream": "ext://sys.stderr",
        },
    },
    "loggers": {
        "uvicorn.error": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
        "uvicorn.access": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
    },
})


TOOL_SERVER_URL = os.getenv("TOOL_SERVER_URL", "http://localhost:8081/sse")
BASE_URL = os.getenv("LLAMA_STACK_BASE_URL", "http://localhost:8321/v1")
API_KEY = os.getenv("LLAMA_STACK_API_KEY", "fake")
TIMEOUT_SECONDS = float(os.getenv("LLAMA_STACK_TIMEOUT_SECONDS", "300"))
PORT = int(os.getenv("PORT", "8001"))
RELOAD = os.getenv("UVICORN_RELOAD", "false").lower() in {"1", "true", "yes", "on"}

app = FastAPI(title="Llama Stack API", version="1.0.0")
logger = logging.getLogger("uvicorn.error")

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

http_client = httpx.Client(
    timeout=httpx.Timeout(TIMEOUT_SECONDS, connect=10.0),
    follow_redirects=True,
    verify=False,
)

client = OpenAI(base_url=BASE_URL, api_key=API_KEY, http_client=http_client)


DEVOPS_RESOURCES = {
    "pods", "deployments", "statefulsets", "daemonsets",
    "services", "routes", "events", "namespaces",
}
DEVOPS_RESTART_RESOURCES = {"pods", "deployments", "statefulsets", "daemonsets"}
DEVOPS_CLUSTER_SCOPED_RESOURCES = {"namespaces"}
SUPPORTED_MODEL_SUFFIXES = {"qwen3-4b", "qwen/qwen3-4b"}
MAX_DEVOPS_OUTPUT_CHARS = 6000
DEVOPS_MAX_OUTPUT_TOKENS = 1536


def is_supported_model(model: str) -> bool:
    model_parts = model.lower().split("/")
    suffix = "/".join(model_parts[-2:])
    return model_parts[-1] == "qwen3-4b" or suffix in SUPPORTED_MODEL_SUFFIXES


def require_supported_model(model: str) -> None:
    if not is_supported_model(model):
        raise HTTPException(status_code=400, detail="Only the qwen3-4b model is supported")


class TOOLCommandResult(BaseModel):
    command: str
    response: str


def execute_devops_operation(
    operation: str,
    resource: str,
    namespace: Optional[str] = None,
    name: Optional[str] = None,
    container: Optional[str] = None,
    all_namespaces: bool = False,
) -> TOOLCommandResult:
    if not isinstance(resource, str) or resource not in DEVOPS_RESOURCES:
        raise ValueError("resource is not supported")
    if not isinstance(operation, str) or operation not in {"get", "describe", "logs", "restart"}:
        raise ValueError("operation is not supported")
    if operation == "restart" and resource not in DEVOPS_RESTART_RESOURCES:
        raise ValueError("restart is supported only for pods, deployments, statefulsets, and daemonsets")
    if not isinstance(all_namespaces, bool):
        raise ValueError("all_namespaces must be a boolean")
    if all_namespaces and operation != "get":
        raise ValueError("all_namespaces is supported only for get")
    is_cluster_scoped = resource in DEVOPS_CLUSTER_SCOPED_RESOURCES
    if is_cluster_scoped and namespace is not None:
        raise ValueError("cluster-scoped resources do not accept a namespace")
    if all_namespaces and namespace is not None:
        raise ValueError("provide either namespace or all_namespaces, not both")
    if not is_cluster_scoped and not all_namespaces and (
        not isinstance(namespace, str)
        or len(namespace) > 63
        or not re.fullmatch(r"[a-z0-9](?:[-a-z0-9]*[a-z0-9])?", namespace)
    ):
        raise ValueError("a valid namespace is required unless all_namespaces is true")
    if operation == "logs" and resource != "pods":
        raise ValueError("logs are supported only for pods")
    if operation in {"describe", "logs", "restart"} and not name:
        raise ValueError(f"{operation} requires a resource name")
    if all_namespaces and name is not None and not is_cluster_scoped:
        raise ValueError("name cannot be used with all_namespaces")
    if name is not None and not isinstance(name, str):
        raise ValueError("name must be a string")
    if name is not None and (
        len(name) > 253
        or not re.fullmatch(r"[a-z0-9](?:[-a-z0-9.]*[a-z0-9])?", name)
        or any(
            len(label) > 63 or not re.fullmatch(r"[a-z0-9](?:[-a-z0-9]*[a-z0-9])?", label)
            for label in name.split(".")
        )
    ):
        raise ValueError("name must be a valid Kubernetes resource name")
    if container is not None and (
        not isinstance(container, str)
        or operation != "logs"
        or len(container) > 63
        or not re.fullmatch(r"[a-z0-9](?:[-a-z0-9]*[a-z0-9])?", container)
    ):
        raise ValueError("container is valid only for logs and must be a valid container name")

    if operation == "get":
        command = ["oc", "get", resource]
        if not is_cluster_scoped:
            if all_namespaces:
                command.append("--all-namespaces")
            else:
                command.extend(["--namespace", namespace])
        if name:
            command.append(name)
    elif operation == "describe":
        command = ["oc", "describe", resource, name]
        if not is_cluster_scoped:
            command.extend(["--namespace", namespace])
    elif operation == "logs":
        command = ["oc", "logs", name, "--namespace", namespace, "--tail=100"]
        if container:
            command.extend(["--container", container])
    elif resource == "pods":
        command = ["oc", "delete", "pod", name, "--namespace", namespace]
    else:
        command = ["oc", "rollout", "restart", f"{resource}/{name}", "--namespace", namespace]

    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=TIMEOUT_SECONDS,
        check=False,
    )
    if result.returncode != 0:
        error = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"oc {operation} failed: {error[:MAX_DEVOPS_OUTPUT_CHARS]}")

    output = result.stdout
    if len(output) > MAX_DEVOPS_OUTPUT_CHARS:
        output = output[:MAX_DEVOPS_OUTPUT_CHARS] + "\n[Output truncated]"
    return TOOLCommandResult(command=" ".join(command), response=output)


def remove_think_blocks(text: str) -> str:
    return re.sub(r"<think>.*?</think>\s*", "", text, flags=re.DOTALL | re.IGNORECASE).strip()


class TOOLMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=8000)


class TOOLRequest(BaseModel):
    prompt: str = Field(..., min_length=1, description="Text prompt to send to the model")
    model: str = Field(default="qwen3-4b", description="Model ID to invoke")
    history: List[TOOLMessage] = Field(default_factory=list, max_length=12)
    context_response: Optional[str] = Field(default=None, max_length=8000)


class TOOLResponse(BaseModel):
    model: str
    response: str
    commands: List[TOOLCommandResult] = Field(default_factory=list)


def build_conversation_input(payload: TOOLRequest) -> List[dict]:
    conversation_input = [
        {"role": message.role, "content": message.content}
        for message in payload.history
    ]
    if payload.context_response:
        conversation_input.append({
            "role": "assistant",
            "content": f"Response being discussed:\n{payload.context_response}",
        })
    conversation_input.append({"role": "user", "content": payload.prompt})
    return conversation_input


# --- Endpoints ---
@app.get("/", include_in_schema=False)
async def frontend() -> FileResponse:
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "base_url": BASE_URL}


@app.get("/models")
async def list_models() -> dict:
    try:
        models = client.models.list()
        return {"models": [model.id for model in models.data if is_supported_model(model.id)]}
    except Exception as exc:  # pragma: no cover - depends on upstream service
        raise HTTPException(status_code=502, detail=f"Unable to fetch models: {exc}") from exc


@app.post("/chat", response_model=TOOLResponse)
async def chat_without_tools(payload: TOOLRequest) -> TOOLResponse:
    require_supported_model(payload.model)
    logger.info(
        "Chat request payload: %s",
        json.dumps({
            "prompt": payload.prompt,
            "model": payload.model,
            "history_messages": len(payload.history),
            "has_context_response": payload.context_response is not None,
        }),
    )
    try:
        response = client.responses.create(
            model=payload.model,
            input=build_conversation_input(payload),
            max_output_tokens=DEVOPS_MAX_OUTPUT_TOKENS,
        )
        api_response = TOOLResponse(
            model=payload.model,
            response=remove_think_blocks(response.output_text),
        )
        logger.info("Chat response payload: %s", json.dumps(api_response.dict()))
        return api_response
    except Exception as exc:  # pragma: no cover - depends on upstream service
        error_detail = f"Chat request failed: {exc}"
        logger.error("Chat response payload: %s", json.dumps({"detail": error_detail}))
        raise HTTPException(status_code=502, detail=error_detail) from exc


@app.post("/devops", response_model=TOOLResponse)
async def devops_agent(payload: TOOLRequest) -> TOOLResponse:
    require_supported_model(payload.model)
    logger.info(
        "DevOps request payload: %s",
        json.dumps({
            "prompt": payload.prompt,
            "model": payload.model,
            "history_messages": len(payload.history),
            "has_context_response": payload.context_response is not None,
        }),
    )

    conversation_input = build_conversation_input(payload)

    tools = [{
        "type": "function",
        "name": "devops_operation",
        "description": (
            "Perform an allowed OpenShift operation. Use get to list or fetch a resource; "
            "to list namespaces, use resource=namespaces and omit namespace and all_namespaces. "
            "For all namespaces "
            "of a namespaced resource, set all_namespaces=true and omit namespace. "
            "describe to inspect one named resource, or logs to read the last 100 lines "
            "from a pod. When explicitly asked to restart, use resource=pods to delete a named "
            "pod so its controller can recreate it, or use deployments, statefulsets, or "
            "daemonsets to restart the named workload with oc rollout restart. A pod without "
            "a controller will not be recreated after deletion. Only these operations and "
            "resources are allowed; never run arbitrary commands or other mutations."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "operation": {
                    "type": "string",
                    "enum": ["get", "describe", "logs", "restart"],
                    "description": "Allowed inspection operation or explicitly requested restart",
                },
                "resource": {
                    "type": "string",
                    "enum": [
                        "pods", "deployments", "statefulsets", "daemonsets",
                        "services", "routes", "events", "namespaces",
                    ],
                },
                "namespace": {
                    "type": "string",
                    "description": "Namespace for namespaced resources; omit for namespaces or all_namespaces get",
                },
                "all_namespaces": {
                    "type": "boolean",
                    "description": "Set true to get a namespaced resource from every namespace",
                },
                "name": {
                    "type": "string",
                    "description": "Optional name for get; required for describe, logs, and restart",
                },
                "container": {
                    "type": "string",
                    "description": "Optional container name when reading pod logs",
                },
            },
            "required": ["operation", "resource"],
            "additionalProperties": False,
        },
    }]

    try:
        initial_response = client.responses.create(
            model=payload.model,
            input=conversation_input,
            tools=tools,
            max_output_tokens=DEVOPS_MAX_OUTPUT_TOKENS,
        )

        logger.info("DevOps initial_response payload: %s", json.dumps(initial_response.dict()))
        
        function_outputs = []
        command_results = []
        function_call_items = [
            item
            for item in getattr(initial_response, "output", [])
            if item.type == "function_call" and item.name == "devops_operation"
        ]
        for item in function_call_items:
            args = json.loads(item.arguments)
            command_result = execute_devops_operation(
                operation=args["operation"],
                resource=args["resource"],
                namespace=args.get("namespace"),
                name=args.get("name"),
                container=args.get("container"),
                all_namespaces=args.get("all_namespaces", False),
            )
            command_results.append(command_result)
            function_outputs.append({
                "type": "function_call_output",
                "call_id": item.call_id,
                "output": command_result.response,
            })

        if function_outputs:
            tool_call_input = list(conversation_input)
            tool_call_input.extend(function_call_items)
            tool_call_input.extend(function_outputs)

            final_response = client.responses.create(
                model=payload.model,
                input=tool_call_input,
                tools=tools,
                max_output_tokens=DEVOPS_MAX_OUTPUT_TOKENS,
            )
            response_text = remove_think_blocks(final_response.output_text)
        else:
            response_text = remove_think_blocks(initial_response.output_text)

        api_response = TOOLResponse(
            model=payload.model,
            response=response_text,
            commands=command_results,
        )
        logger.info("DevOps response payload: %s", json.dumps(api_response.dict()))
        return api_response

    except Exception as exc:  # pragma: no cover - depends on upstream service and oc
        error_detail = f"DevOps request failed: {exc}"
        logger.error("DevOps response payload: %s", json.dumps({"detail": error_detail}))
        raise HTTPException(status_code=502, detail=error_detail) from exc


if __name__ == "__main__":
    uvicorn.run("app:app", host="0.0.0.0", port=PORT, reload=RELOAD)