# Single-case FilArkiv intake

Target: amiriteorg/tetragon, base 7a5ed07b6371e26d1083766e6e8d1a737f3b5e62. Independent of the optional Hetzner CLI patch.

From your Tetragon checkout, run `sh /absolute/path/to/unzipped/install.sh` and restart FreeCAD with the workbench linked to this checkout. The installer applies the changes only. It does not commit, use credentials or contact the portal. Use the same checkout for Studio and its CLI.

1. Open a project and go to Sources → Import FilArkiv case.
2. Select København or Frederiksberg. Copy the project address if available and open FilArkiv in your system browser.
3. Sign in directly with MitID. Check the property and case, then download only the plan PDFs you may retain. Leave the Tetragon dialog open. If the browser session expires, sign in again there.
4. Enter the municipal case number, choose the downloaded PDFs from that case and review their paths. Confirm with Import plans. Changing municipality or case clears the selection.
5. Check Sources for the municipality, case number, filename and hash. An existing reference keeps its first note. For multiple cases repeat the workflow separately. A failure during import can leave earlier files attached. Inspect Sources and retry the remaining files.

No search automation, download interception, directory watcher, session transfer, municipal credentials or cloud uploads. The address and case match are the operator's responsibility. The file check looks for a PDF header, regular local file, .pdf suffix and size limit. It does not validate document safety or content. Review files first. The CLI accepts an optional --note on the reference command. Source notes are local metadata, so avoid adding personal details.

[FilArkiv help](https://public.filarkiv.dk/Help) covers Masseudtræk. Obtain a municipal agreement for large or recurring extraction. This workflow is for individual projects.

## Verification

Run `uv run pytest -q tests/test_filarkiv_case.py`. On FreeCAD verify both browser destinations, cancellation, project switching, multi-file import, deduplication and reopening the saved project. A fresh source should increment the revision once. To remove just these changes, use `git apply -R --check /path/to/filarkiv-case.patch` followed by `git apply -R /path/to/filarkiv-case.patch` if clean. Imported files stay in the project.
