#!/usr/bin/env python3
"""
Create a record-based metadata curation task in Synapse.

This script automatically:
- Creates a RecordSet with schema binding (optional)
- Creates a CurationTask for record-based metadata
- Creates a DataGrid interface for the RecordSet
- Opens a new task's Grid session to anyone with EDIT access on the RecordSet
  (SOURCE_BENEFACTOR), so contributors share one session instead of each
  working in a private copy; override with --authorization-mode. A rerun
  that updates an existing task keeps its mode unless one is given.

Requirements:
  synapseclient>=4.14.0 (4.12.0 for the synapseclient.extensions.curator module;
  4.14.0 for synapseclient.models.curation.AuthorizationMode and the
  create_record_based_metadata_task authorization_mode argument)
  pandas (required by synapseclient's create_record_based_metadata_task, but not
  installed as a synapseclient dependency)
"""

import argparse
import json
import os
import sys
from pathlib import Path


def load_schema_uri(template_name_or_uri: str, schema_dir: str = "registered-json-schemas") -> str:
    """
    Load the schema URI from a registered JSON schema file or return external URI.

    Args:
        template_name_or_uri: Template name (e.g., 'ImagingAssayTemplate') or full schema URI
        schema_dir: Directory containing schema files (only used for local templates)

    Returns:
        Schema URI string in short format (e.g., 'org.synapse.nf-datalandscape-0.2.0')

    Raises:
        FileNotFoundError: If schema file doesn't exist
        KeyError: If $id field is missing from schema
    """
    # Check if it's a full URI
    if template_name_or_uri.startswith('http://') or template_name_or_uri.startswith('https://'):
        # Extract short-form ID from full URL
        # Example: https://repo-prod.prod.sagebase.org/repo/v1/schema/type/registered/org.synapse.nf-datalandscape-0.2.0
        # -> org.synapse.nf-datalandscape-0.2.0
        return template_name_or_uri.split('/')[-1]

    # Local template name - load from file (case-insensitive: 'datalandscape'
    # matches 'DataLandscape.json' just like the properly-cased name would)
    repo_root = Path(__file__).parent.parent
    schema_file = repo_root / schema_dir / f"{template_name_or_uri}.json"

    if not schema_file.exists():
        match = next(
            (f for f in (repo_root / schema_dir).glob("*.json")
             if f.stem.lower() == template_name_or_uri.lower()),
            None
        )
        if match is None:
            raise FileNotFoundError(
                f"Schema file not found: {schema_file}\n"
                f"Available templates in {schema_dir}/:\n" +
                "\n".join(f"  - {f.stem}" for f in sorted((repo_root / schema_dir).glob("*.json")))
            )
        schema_file = match

    with open(schema_file, 'r') as f:
        schema = json.load(f)

    if "$id" not in schema:
        raise KeyError(f"Schema file {schema_file} is missing required '$id' field")

    # Extract short-form ID from $id field (which may be a full URL)
    schema_id = schema["$id"]
    if schema_id.startswith('http://') or schema_id.startswith('https://'):
        return schema_id.split('/')[-1]

    return schema_id


def resolve_principal_id(identifier: str, syn) -> str:
    """
    Resolve a username, team name, or numeric ID to a Synapse principal ID.

    Synapse does not support looking up principals by email address, so emails
    are not accepted.

    Tries a user profile lookup first, then falls back to a team lookup.

    Args:
        identifier: Username, team name, or numeric user/team ID
        syn: Authenticated Synapse client

    Returns:
        The resolved principal ID as a string

    Raises:
        ValueError: If identifier does not resolve to a user or team
    """
    try:
        profile = syn.getUserProfile(identifier)
        return str(profile.ownerId)
    except Exception:
        pass

    try:
        team = syn.getTeam(identifier)
        return str(team.id)
    except Exception:
        pass

    raise ValueError(
        f"Could not resolve '{identifier}' to a Synapse user or team. "
        "Provide a username, team name, or numeric principal ID "
        "(Synapse does not support lookup by email address)."
    )


def create_recordset_task(
    folder_id: str,
    record_set_name: str,
    template: str,
    record_set_description: str = None,
    curation_task_name: str = None,
    upsert_keys: list = None,
    instructions: str = "Please add metadata records",
    bind_schema: bool = True,
    assignee: str = None,
    authorization_mode: str = None,
    auth_token: str = None
) -> dict:
    """
    Create a record-based metadata curation task.

    Automatically creates RecordSet, CurationTask, and DataGrid.
    Project ID is derived from the folder.

    Args:
        folder_id: Synapse folder ID associated with the RecordSet
        record_set_name: Name/identifier for the RecordSet
        template: Template name (e.g., 'ImagingAssayTemplate') or full schema URI
        record_set_description: Description of the RecordSet's purpose (optional)
        curation_task_name: Name for the curation task (auto-generated if None)
        upsert_keys: List of field names that uniquely identify records (default: ['id'])
        instructions: Instructions for data contributors
        bind_schema: Whether to bind JSON schema to RecordSet (default: True)
        assignee: Username, team name, or numeric principal ID to assign the task
                  to (optional)
        authorization_mode: Who may join the task's Grid session.
                  'SOURCE_BENEFACTOR' lets anyone with EDIT access on the
                  RecordSet's benefactor join the same session, so contributors
                  collaborate on one grid instead of each opening a private copy.
                  'SESSION_OWNER' restricts it to whoever opened the session and
                  their team. None (default) means SOURCE_BENEFACTOR for a new task
                  and leaves an existing task's mode unchanged.
        auth_token: Synapse authentication token (if None, reads from env)

    Returns:
        Dictionary with recordset_id, task_id, data_grid_id, schema_uri, and project_id
    """
    from synapseclient import Synapse

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from create_curation_task import (
        authorization_mode_value,
        parse_authorization_mode,
        resolve_authorization_mode,
    )

    requested_authorization_mode = parse_authorization_mode(authorization_mode)

    # Get auth token
    if auth_token is None:
        auth_token = os.environ.get('SYNAPSE_AUTH_TOKEN')
        if not auth_token:
            raise ValueError(
                "No authentication token provided. "
                "Set SYNAPSE_AUTH_TOKEN environment variable or pass auth_token parameter"
            )

    # Initialize Synapse client
    syn = Synapse()
    syn.login(authToken=auth_token)

    # Get folder to derive project ID
    print(f"Getting folder information: {folder_id}")
    folder = syn.get(folder_id, downloadFile=False)

    # Try to get project ID - may need to traverse hierarchy
    project_id = None
    if hasattr(folder, 'properties') and folder.properties:
        project_id = folder.properties.get('projectId')

    # If not in properties, traverse parent hierarchy to find project
    if not project_id:
        print("  Project ID not in folder properties, traversing hierarchy...")
        current = folder
        while current.get('concreteType') != 'org.sagebionetworks.repo.model.Project':
            parent_id = current.get('parentId')
            if not parent_id:
                raise ValueError(f"Could not find project for folder {folder_id}")
            current = syn.get(parent_id, downloadFile=False)
        project_id = current.id

    print(f"  Project: {project_id}")

    # Resolve assignee, if one was given
    assignee_principal_id = None
    if assignee:
        print(f"\nResolving assignee: {assignee}")
        assignee_principal_id = resolve_principal_id(assignee, syn)
        print(f"  Principal ID: {assignee_principal_id}")

    # Load schema URI
    print(f"\nLoading schema: {template}")
    schema_uri = load_schema_uri(template)
    print(f"  Schema URI: {schema_uri}")

    # Set defaults
    if record_set_description is None:
        record_set_description = f"RecordSet for {record_set_name}"

    if curation_task_name is None:
        curation_task_name = record_set_name

    print(f"\nCreating record-based metadata task...")
    print(f"  Project: {project_id}")
    print(f"  Folder: {folder_id}")
    print(f"  RecordSet Name: {record_set_name}")
    print(f"  Task Name: {curation_task_name}")
    print(f"  Upsert Keys: {upsert_keys if upsert_keys else 'Not specified'}")
    print(f"  Bind Schema: {bind_schema}")
    print(f"  Assignee: {assignee_principal_id or 'Not specified'}")
    authorization_mode_to_send = resolve_authorization_mode(
        requested_authorization_mode, project_id, curation_task_name
    )

    # Import the helper function from synapseclient
    try:
        from synapseclient.extensions.curator import create_record_based_metadata_task
    except ImportError as e:
        # create_record_based_metadata_task imports pandas, which synapseclient does not
        # install itself, so a missing pandas looks identical to a stale synapseclient here.
        if getattr(e, "name", None) == "pandas":
            raise ImportError(
                "Record-based tasks require pandas, which synapseclient does not install:\n"
                "  pip install pandas"
            ) from e
        raise ImportError(
            "The create_record_based_metadata_task function is not available. "
            "Please upgrade synapseclient to 4.14.0 or later:\n"
            "  pip install 'synapseclient>=4.14.0'"
        ) from e

    # Create the record-based metadata task
    # Build kwargs to conditionally include upsert_keys
    task_kwargs = {
        'synapse_client': syn,
        'project_id': project_id,
        'folder_id': folder_id,
        'record_set_name': record_set_name,
        'record_set_description': record_set_description,
        'curation_task_name': curation_task_name,
        'instructions': instructions,
        'schema_uri': schema_uri,
        'bind_schema_to_record_set': bind_schema,
        'authorization_mode': authorization_mode_to_send
    }

    # Only include upsert_keys if provided
    if upsert_keys is not None:
        task_kwargs['upsert_keys'] = upsert_keys

    if assignee_principal_id is not None:
        task_kwargs['assignee_principal_id'] = assignee_principal_id

    record_set, curation_task, data_grid = create_record_based_metadata_task(**task_kwargs)

    print(f"\n✓ Record-based curation task created successfully!")
    print(f"  RecordSet ID: {record_set.id}")
    print(f"  Task ID: {curation_task.task_id}")
    print(f"  DataGrid Session ID: {data_grid.session_id}")
    print(f"  Authorization mode: {authorization_mode_value(curation_task) or 'unset'}")

    return {
        "recordset_id": record_set.id,
        "task_id": curation_task.task_id,
        "data_grid_session_id": data_grid.session_id,
        "schema_uri": schema_uri,
        "project_id": project_id,
        "folder_id": folder_id,
        "record_set_name": record_set_name,
        "assignee_principal_id": assignee_principal_id,
        "authorization_mode": authorization_mode_value(curation_task)
    }


def main():
    parser = argparse.ArgumentParser(
        description="Create a record-based metadata curation task in Synapse",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Create recordset task with schema binding (default)
  python create_recordset_task.py \\
    --folder-id syn87654321 \\
    --recordset-name "YIA_Smith_2025" \\
    --template DataLandscape

  # Create task with custom parameters and upsert keys
  python create_recordset_task.py \\
    --folder-id syn87654321 \\
    --recordset-name "DDI_Doe_2026" \\
    --template DataLandscape \\
    --description "Data sharing plan" \\
    --task-name "DataLandscape_Curation" \\
    --upsert-keys study name \\
    --instructions "Please fill out Data Landscape records"

  # Assign the task to a user or team
  python create_recordset_task.py \\
    --folder-id syn87654321 \\
    --recordset-name "Portal" \\
    --template $URI \\
    --assignee 273957

  # Skip schema binding
  python create_recordset_task.py \\
    --folder-id syn87654321 \\
    --recordset-name "Allaway_2025" \\
    --template DataLandscape \\
    --no-bind-schema

  # Use external schema URI
  python create_recordset_task.py \\
    --folder-id syn87654321 \\
    --recordset-name "Publication" \\
    --template $URI

Environment Variables:
  SYNAPSE_AUTH_TOKEN    Synapse authentication token (required)

Notes:
  - Project ID is automatically derived from the folder
  - RecordSet is a structured data container for (meta)data records
  - Upsert keys define which fields uniquely identify each record
  - Schema binding validates records against the JSON schema
  - DataGrid provides a UI for editing records
        """
    )

    parser.add_argument(
        '--folder-id',
        required=True,
        help='Synapse folder ID associated with the RecordSet (e.g., syn87654321)'
    )

    parser.add_argument(
        '--recordset-name',
        required=True,
        help='Name/identifier for the RecordSet (e.g., "MyDataRecords")'
    )

    parser.add_argument(
        '--template',
        required=True,
        help='Template name, case-insensitive (e.g., ImagingAssayTemplate or imagingassaytemplate) or full schema URI'
    )

    parser.add_argument(
        '--description',
        default=None,
        help='Description of the RecordSet purpose (auto-generated if not provided)'
    )

    parser.add_argument(
        '--task-name',
        default=None,
        help='Name for the curation task (auto-generated if not provided)'
    )

    parser.add_argument(
        '--upsert-keys',
        nargs='+',
        default=None,
        help='Field names that uniquely identify records'
    )

    parser.add_argument(
        '--instructions',
        default='Please update records',
        help='Instructions for data contributors'
    )

    parser.add_argument(
        '--assignee',
        default=None,
        help='Username, team name, or numeric principal ID to assign the task to'
    )

    parser.add_argument(
        '--authorization-mode',
        choices=['SOURCE_BENEFACTOR', 'SESSION_OWNER'],
        default=None,
        help=(
            'Who may join the task\'s Grid session. SOURCE_BENEFACTOR lets anyone with '
            'EDIT access on the RecordSet collaborate in one shared session; '
            'SESSION_OWNER restricts it to whoever opened the session and their team. '
            'If omitted, a new task gets SOURCE_BENEFACTOR and an existing task keeps '
            'its mode. Changing the mode of an existing task resets its active Grid '
            'session.'
        )
    )

    parser.add_argument(
        '--bind-schema',
        action='store_true',
        default=True,
        help='Bind JSON schema to RecordSet (default: True)'
    )

    parser.add_argument(
        '--no-bind-schema',
        action='store_false',
        dest='bind_schema',
        help='Skip binding JSON schema to RecordSet'
    )

    parser.add_argument(
        '--output-format',
        choices=['json', 'github'],
        default='json',
        help='Output format: json for testing, github for GitHub Actions (default: json)'
    )

    args = parser.parse_args()

    try:
        result = create_recordset_task(
            folder_id=args.folder_id,
            record_set_name=args.recordset_name,
            template=args.template,
            record_set_description=args.description,
            curation_task_name=args.task_name,
            upsert_keys=args.upsert_keys,
            instructions=args.instructions,
            bind_schema=args.bind_schema,
            assignee=args.assignee,
            authorization_mode=args.authorization_mode
        )

        if args.output_format == 'github':
            # Output for GitHub Actions
            github_output = os.environ.get('GITHUB_OUTPUT')
            if github_output:
                with open(github_output, 'a') as f:
                    f.write(f"recordset_id={result['recordset_id']}\n")
                    f.write(f"task_id={result['task_id']}\n")
                    f.write(f"data_grid_session_id={result['data_grid_session_id']}\n")
                    f.write(f"schema_uri={result['schema_uri']}\n")
                    f.write(f"project_id={result['project_id']}\n")
                    f.write(f"folder_id={result['folder_id']}\n")
                    f.write(f"record_set_name={result['record_set_name']}\n")
                    f.write(f"assignee_principal_id={result['assignee_principal_id']}\n")
                    f.write(f"authorization_mode={result['authorization_mode']}\n")
            else:
                print("\nGitHub Actions outputs:")
                for key, value in result.items():
                    print(f"{key}={value}")
        else:
            # JSON output for testing
            print("\nResult:")
            print(json.dumps(result, indent=2))

        return 0

    except Exception as e:
        print(f"\n✗ Error: {e}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
