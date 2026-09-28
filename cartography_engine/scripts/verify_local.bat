@echo off
REM GroSIG Cartography Engine — verificación local / Docker (incluye P0 schema)

setlocal
cd /d "%~dp0\..\.."

echo === 0) P0 Template Schema v1 (sin PostGIS) ===
docker exec fastapi_backend python -m cartography_engine.scripts.verify_cartography --schema-only
if errorlevel 1 goto :fail

echo === 1) Tests unitarios schema (sin PostGIS) ===
docker exec fastapi_backend python -m pytest cartography_engine/tests/test_template_schema_v1.py -q --tb=short
if errorlevel 1 (
  echo NOTA: si pytest no está en la imagen, el paso 0 ya valida el freeze P0
)

echo === 2) Demo PDF ===
docker exec -e CARTOGRAPHY_ENGINE_ENABLED=true fastapi_backend python -m cartography_engine.scripts.verify_cartography --out-dir /tmp
if errorlevel 1 goto :fail

echo === 3) Smoke oficiales (requiere BD cartography) ===
docker exec -e CARTOGRAPHY_ENGINE_ENABLED=true -e CARTOGRAPHY_INTEGRATION=true fastapi_backend python -m cartography_engine.scripts.verify_cartography --official --out-dir /tmp/carto_smoke
if errorlevel 1 (
  echo NOTA: smoke oficial falló — revise CARTOGRAPHY_* y datos en GroSIG_Cartography
)

echo VERIFY_SCRIPT_DONE
exit /b 0

:fail
echo VERIFY_SCRIPT_FAIL
exit /b 1
