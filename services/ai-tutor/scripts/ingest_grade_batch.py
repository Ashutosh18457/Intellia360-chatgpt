"""Dry-run by default batch preview using the existing ingestion service."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path: sys.path.insert(0,str(ROOT))
from app.config import get_settings
from app.ingestion.document_registry import SQLiteDocumentRegistry
from app.ingestion.ingestion_service import KnowledgeIngestionService
from app.ingestion.ingestion_result import IngestionError
from app.ingestion.validator import DocumentValidationError
from app.schemas.knowledge import DocumentMetadataInput

def main() -> int:
    parser=argparse.ArgumentParser(description="Preview or execute a Grade 3 chapter batch (dry-run default).")
    parser.add_argument("--manifest",type=Path,default=ROOT/"data/prepared_curriculum/grade3_chapters/grade3_batch_manifest.json")
    mode=parser.add_mutually_exclusive_group(); mode.add_argument("--dry-run",action="store_true"); mode.add_argument("--execute",action="store_true")
    parser.add_argument("--replace",action="store_true")
    parser.add_argument("--dataset-tier",choices=["development","test","production"],default="development")
    parser.add_argument("--json",action="store_true")
    parser.add_argument("--output",type=Path,help="Write the JSON summary directly as UTF-8 to this path.")
    args=parser.parse_args(); dry=not args.execute
    items=json.loads(args.manifest.read_text(encoding="utf-8")); settings=get_settings()
    registry=SQLiteDocumentRegistry(settings=settings,create_if_missing=False)
    service=KnowledgeIngestionService(settings=settings,registry=registry)
    results=[]
    for item in items:
        try:
            metadata=dict(item["metadata"]); metadata["dataset_tier"]=args.dataset_tier
            path=(args.manifest.parent/item["file_path"]).resolve()
            report=service.ingest_document(path,DocumentMetadataInput.model_validate(metadata),dry_run=dry,replace=args.replace)
            results.append(report.model_dump(mode="json"))
        except (DocumentValidationError,IngestionError,ValueError,OSError) as exc:
            results.append({"success":False,"document_id":item.get("metadata",{}).get("document_id"),"error_code":getattr(exc,"code",type(exc).__name__),"error":str(exc)[:500]})
    n_chunks=sum(x.get("total_chunks",0) for x in results)
    summary={"dry_run":dry,"dataset_tier":args.dataset_tier,"documents":len(results),"completed_documents":sum(x.get("success") is True for x in results),"validation_errors":sum("error_code" in x for x in results),"empty_files":sum(x.get("error_code")=="EMPTY_DOCUMENT" for x in results),"oversize_files":sum(x.get("error_code")=="FILE_TOO_LARGE" for x in results),"total_chunks":n_chunks,"embedded_vectors":sum(x.get("embedded_vectors",0) for x in results),"indexed_vectors":sum(x.get("indexed_vectors",0) for x in results),"failed_documents":sum(x.get("success") is False for x in results),"rollbacks":sum(bool(x.get("rollback_performed")) for x in results),"token_min":min((x["chunk_token_estimate_min"] for x in results if "chunk_token_estimate_min" in x),default=None),"token_max":max((x["chunk_token_estimate_max"] for x in results if "chunk_token_estimate_max" in x),default=None),"token_avg_weighted":round(sum(x.get("chunk_token_estimate_avg",0)*x.get("total_chunks",0) for x in results)/n_chunks,2) if n_chunks else None,"gemini_embedding_api_called":any(x.get("gemini_embedding_api_called",False) for x in results) if dry else any(x.get("embedded_vectors",0)>0 for x in results),"registry_modified":any(x.get("registry_modified",False) for x in results) if dry else any(x.get("action") not in (None,"skipped_duplicate") for x in results),"vector_store_modified":any(x.get("vector_store_modified",False) for x in results) if dry else any(x.get("indexed_vectors",0)>0 or x.get("rollback_performed",False) for x in results),"results":results}
    rendered=json.dumps(summary,ensure_ascii=False,indent=2)+"\n"
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(rendered,encoding="utf-8",newline="\n")
    else: print(rendered)
    return 1 if summary["validation_errors"] else 0

if __name__=="__main__": raise SystemExit(main())
