"""Diagnostic script for Data Refresh orphan version sync issue."""
import sys
import traceback

print("=" * 80)
print("DIAGNOSTIC 1: List geo backup tables")
print("=" * 80)
try:
    from database import get_geo_db
    from tables import GEO_SCHEMA
    
    with get_geo_db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT c.relname 
                FROM pg_class c 
                JOIN pg_namespace n ON n.oid=c.relnamespace 
                WHERE n.nspname=%s 
                  AND c.relkind='r' 
                  AND c.relname LIKE '%%__dr_ver_%%' 
                ORDER BY 1
            """, (GEO_SCHEMA,))
            rows = cur.fetchall()
    
    print(f'GEO_SCHEMA: {GEO_SCHEMA}')
    print(f'count: {len(rows)}')
    print('\nFirst 25 tables:')
    for r in rows[:25]:
        print(repr(r))
    
    backup_tables = [r[0] for r in rows]
except Exception as e:
    print(f"ERROR: {e}")
    traceback.print_exc()
    backup_tables = []

print("\n" + "=" * 80)
print("DIAGNOSTIC 2: Check _IDENT against backup table names")
print("=" * 80)
try:
    from data_refresh.versions import _IDENT
    
    print(f'_IDENT pattern: {_IDENT.pattern}')
    
    failed_ident = []
    passed_ident = []
    
    for table_name in backup_tables:
        match = _IDENT.match(table_name)
        if match:
            passed_ident.append((table_name, match.groups()))
        else:
            failed_ident.append(table_name)
    
    print(f'\nTables passing _IDENT: {len(passed_ident)}')
    print(f'Tables failing _IDENT: {len(failed_ident)}')
    
    if failed_ident:
        print('\nFailed tables (first 10):')
        for t in failed_ident[:10]:
            print(f'  {t}')
    
    if passed_ident:
        print('\nPassed tables (first 10):')
        for t, groups in passed_ident[:10]:
            print(f'  {t} -> {groups}')
    
except Exception as e:
    print(f"ERROR: {e}")
    traceback.print_exc()

print("\n" + "=" * 80)
print("DIAGNOSTIC 3: Run sync_orphan_spatial_versions and list_versions")
print("=" * 80)
try:
    from data_refresh.versions import sync_orphan_spatial_versions, list_versions
    
    print('Running sync_orphan_spatial_versions()...')
    sync_meta = sync_orphan_spatial_versions()
    
    print('\nSync metadata:')
    for key, value in sync_meta.items():
        print(f'  {key}: {value}')
    
    print('\nRunning list_versions(sync_orphans=False)...')
    versions = list_versions(sync_orphans=False)
    print(f'Versions count: {len(versions)}')
    
    if versions:
        print('\nFirst 5 versions:')
        for v in versions[:5]:
            print(f'  {v}')
    
except Exception as e:
    print(f"ERROR: {e}")
    traceback.print_exc()

print("\n" + "=" * 80)
print("DIAGNOSTIC 4: Manual register_version on first orphan")
print("=" * 80)
try:
    from data_refresh.versions import register_version
    
    if backup_tables:
        first_table = backup_tables[0]
        print(f'Attempting to register: {first_table}')
        
        result = register_version(first_table)
        print(f'Success! Result: {result}')
    else:
        print('No backup tables found to test')
    
except Exception as e:
    print(f"ERROR during register_version: {e}")
    print('\nFull traceback:')
    traceback.print_exc()

print("\n" + "=" * 80)
print("DIAGNOSTIC 5: Check atlas_admin.data_refresh_versions row count")
print("=" * 80)
try:
    from database import get_db
    
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT COUNT(*) 
                FROM atlas_admin.data_refresh_versions
            """)
            count = cur.fetchone()[0]
    
    print(f'atlas_admin.data_refresh_versions row count: {count}')
    
    # Also get some sample rows
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT version_id, base_table, is_spatial, created_at 
                FROM atlas_admin.data_refresh_versions 
                ORDER BY created_at DESC 
                LIMIT 5
            """)
            sample_rows = cur.fetchall()
    
    if sample_rows:
        print('\nLast 5 registered versions:')
        for row in sample_rows:
            print(f'  {row}')
    
except Exception as e:
    print(f"ERROR: {e}")
    traceback.print_exc()

print("\n" + "=" * 80)
print("DIAGNOSTIC COMPLETE")
print("=" * 80)
