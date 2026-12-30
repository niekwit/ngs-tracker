# Workflow runs

A Workflow Run is the core record in NGS Tracker. It belongs to a project and captures everything about a single pipeline execution.

## Creating a run

When creating or editing a run you can fill in:

| Field             | Notes                                               |
| ----------------- | --------------------------------------------------- |
| **Project**       | Required. Cannot be changed after creation.         |
| **Run date**      | Defaults to today.                                  |
| **Status**        | Completed / Running / Pending / Failed              |
| **Workflow**      | Selected from the registered workflow list          |
| **Release tag**   | Fetched live from GitHub after a workflow is chosen |
| **CRISPR screen library** | Only for the `crispr-screens` workflow, and only if [libraries](workflows.md#crispr-screen-libraries) have been added |
| **Genome & release** | Reference genome and annotation release, e.g. `hg38` and `Ensembl 113`. Not shown for `crispr-screens` and `gps-orfeome`. See [Genome from the config](#genome-from-the-config) |
| **Description**   | Short free-text summary                             |
| **Tags**          | Tick from the default list; add new tags inline     |
| **Notes**                | Long-form Markdown text                                    |
| **Backup status**        | Per-location checkboxes with optional storage path         |
| **Shared storage path**  | Cloud/network path shared with the researcher (optional)   |

![Create New Run](_static/screenshots/create_new_run.png)

### Importing a researcher's spreadsheet

A researcher can fill in the run details in Excel:

1. On the **Workflows** page, click **Download Template** and send the file to the researcher.
2. They fill in the yellow cells: workflow, version, run date, status, description, genome, genome release, notes, and Yes or No for each default tag.
3. On the new-run form, choose the returned file under **Import from researcher spreadsheet**.

This only fills in the form. Choose the project, check the fields, and save the run yourself.

## Duplicate detection

NGS Tracker checks whether another non-trashed run already exists with the same **workflow name**, **project**, and **calendar date**. If one is found:

- **Run detail page** — a persistent yellow warning banner appears every time the run is viewed, with links to all duplicate runs. The banner remains visible until one of the duplicates is deleted.
- **Web form (at creation)** — the same warning also fires as a flash message immediately after a new duplicate run is saved.
- **REST API** — the create response body includes `"duplicate_warning": true` and `"duplicate_of": [<id>, ...]` alongside the normal 201 payload.

The check is date-based (same day), not time-based, so re-running a pipeline later the same day is still flagged. Delete whichever run was submitted accidentally. Two runs are not flagged if both have a description and these differ, or if both have samples and these differ, see [Filtering by duplicates](#filtering-by-duplicates).

![duplicate_runs](_static/screenshots/duplicates.png)

## Workflow system badge

When a workflow is selected in the form, a coloured pill badge immediately shows the workflow system — Snakemake (green), Nextflow (orange), CWL (blue), or Other (grey). The badge also appears on the run detail page next to the workflow name.

## Run templates

Any run can be saved as a named template (**Save as Template** button on the detail page). Templates store the workflow name, release tag, and description. They appear in a picker at the top of the new-run form.

Templates are stored in `~/.ngs-tracker/run_templates.json` and managed via the **Workflows** page.

## Cloning a run

The **Clone** button on a run detail page makes a new run in the same project, with status **Pending** and the current date, and opens it for editing. It copies the workflow, release tag, description, tags, notes, and backup records.

The genome, genome release, CRISPR library, shared storage path, samples, and files are not copied. The backup records still point to the copies of the original run, so change them once the new run has its own backup.

## Config files

Upload a YAML or JSON config/params file using the **Config** file type. If the file parses as a dictionary, it is displayed as a **collapsible tree** on the run detail page:

- Top-level values are visible right away
- Sections with nested keys are collapsed — click one to expand it
- An **Expand all / Collapse all** button controls the entire tree at once
- The raw file is always available for download

Files that do not parse as YAML/JSON (e.g. a Nextflow Groovy `.config` file) are stored and available for download but no tree is shown.

![config](_static/screenshots/config.png)

### Genome from the config

When you upload a config file on the run detail page, empty genome fields of the run are filled in from it: **Genome** from the key `genome`, and **Genome release** from `ensembl_genome_build` (`113` becomes `Ensembl 113`). Fields that already have a value are kept. Config files attached via the REST API do not fill in these fields.

### Config diff

When a run has a parsed config, a **Compare Config** button appears on the detail page. Select any other run that also has a parsed config and the comparison page shows a three-column table:

| Colour | Meaning                            |
| ------ | ---------------------------------- |
| Yellow | Value changed between the two runs |
| Red    | Key only in run A (removed)        |
| Green  | Key only in run B (added)          |
| Plain  | Identical in both                  |

Nested keys are flattened to dot-notation (e.g. `params.threads`). A **Hide unchanged** toggle collapses identical rows.

![config_diff](_static/screenshots/config_diff.png)

## Sample sheets

Upload a CSV or TSV sample sheet via the **Upload CSV** button on the run detail page. After upload:

1. You are taken to a confirmation page
2. Choose which column contains the sample names
3. Rename entries if needed
4. Click **Confirm** to link the samples to the run and create sample records in the project

The sample sheet is rendered as a full scrollable table with a sticky header on the run detail page.

![samples](_static/screenshots/samples.png)

### Samples from the config

For some workflows, NGS Tracker can read the samples from the config file. An **Extract from config** button then appears in the sample sheet card. It opens a page where you choose which samples to link, and can change their names and descriptions. Confirming replaces the samples that were linked to the run before.

## Sample Info files

Attach a file with type **Sample Info** to drive the **Samples from Sample Info** confirmation page (and the [`POST /api/runs/<id>/samples`](api.md#post-apirunsidsamples) endpoint), which link parsed samples into the project.

Most workflows use a `config/samples.csv` with a `sample` column plus metadata columns — this is parsed generically, so any workflow following the convention works without code changes:

- The `sample` column (case-insensitive) gives each sample's name; blank names and duplicates are skipped.
- A description is built from whichever of these columns are present, in order: `genotype`, `treatment`, `condition`, `factor` — joined with spaces, skipping empty/`None`/`NA` values.
- `reference: yes/true/1` appends `(reference)`.
- A non-empty `control` column appends `(control: <value>)` — used by workflows (e.g. ChIP-seq, RIP-seq, eCLIP) where it names the input/control sample.
- A `batch` column appends `(batch <value>)`, but only when the sheet has more than one distinct batch value.
- Other columns (e.g. `adapter`, `url`) are ignored.

For example, a row with `genotype=siCtrl, reference=yes` produces the description `siCtrl (reference)`.

CRISPR screens are a special case: a `stats.csv` with `test`/`control` columns is tried first for that workflow, listing every sample named in either column.

## File attachments

Multiple files can be uploaded at once. Each batch is assigned a **type** and an optional description:

| Type          | Typical contents                                        |
| ------------- | ------------------------------------------------------- |
| Config        | YAML/JSON pipeline config or params file                |
| Mapping Rates | CSV with per-sample alignment mapping rates (see below) |
| MAGeCK Results | MAGeCK gene summary; hits are stored per comparison (see below) |
| Sample Info   | Metadata spreadsheets                                   |
| QC            | MultiQC HTML, FastQC reports                            |
| Results       | Count matrices, VCF files, peak calls                   |
| Snakemake Log | Snakemake main log; the runtime is read from it         |
| Other         | Anything else                                           |

Images (PNG, JPG, SVG, WEBP, …) and PDFs open in an **inline lightbox** — no download required.

If you change the type of an attached file to **Config**, **Mapping Rates** or **MAGeCK Results**, NGS Tracker reads it again as that type. MAGeCK results then get the default cutoff; to use another one, upload the file again. Changing the type to **Snakemake Log** does not set the runtime. For that, delete the file and upload it again as a log: with two copies, the runtime would be counted twice.

### Mapping rates

Upload a CSV file with exactly two columns — `sample` and `mapping_rate` — to get an interactive bar chart directly on the run detail page:

```text
sample,mapping_rate
Sample_A,87.3
Sample_B,82.1
Sample_C,45.6
```

NGS Tracker renders a **bar chart** for each mapping rates file attached to the run. A red dashed line marks the workflow's mapping rate cutoff:

- If all samples meet the cutoff, a green banner confirms this.
- If any samples fall below it, an orange warning banner lists the failing sample names.

The cutoff threshold is configured **per workflow** on the [Workflows](workflows.md) page (default: 60 %). Multiple mapping rates files can be attached to the same run — each produces its own chart.

![mapping_rates](_static/screenshots/mapping_rates.png)

### MAGeCK results

Attach a MAGeCK (RRA) `gene_summary.txt` with file type **MAGeCK Results** to store the hits of a CRISPR screen comparison. When uploading in the UI, choose the cutoff column (`fdr`, `p-value` or `score`) and value (default: `fdr` ≤ 0.25); genes at or below the cutoff in the `pos|` columns are stored as **enriched** hits and those in the `neg|` columns as **depleted** hits. Each file is one *comparison*, named after the file (without `.gene_summary.txt`).

From a workflow config, using the client:

```yaml
files:
  - path: results/mageck/*/*CNV-corrected/*.gene_summary.txt
    type: mageck_results
    cutoff_column: fdr       # score|p-value|fdr
    cutoff_value: 0.25
```

If a glob matches several files with the same name, the differing directory names are used as comparison names. Set `comparison:` on the entry to choose the name explicitly.

The run detail page and the [PDF report](#pdf-report) list the enriched and depleted genes per comparison (alphabetically), followed by **overlapping hits** — genes that are a hit in the same direction in more than one comparison. Overlaps are reported between comparisons within the run, and between this run and every other run with MAGeCK results from the **same research group** (gene symbols are compared case-insensitively). Trashed runs are ignored.

**Download XLSX** on the Overlapping Hits card exports both overlap tables as a spreadsheet — one row per overlapping gene, on separate "Within run" and "Across runs" sheets — for further filtering or sharing outside NGS Tracker.

## Tags

Tags are free-text labels shared across all runs. A default list is maintained in Settings. When creating or editing a run:

- Tick tags from the default list
- Type a new tag to add it to the defaults automatically and select it
- Tags appear as clickable badges on the run detail page and link to a filtered view of all runs with that tag

## Shared storage path

The **Shared storage path** field stores the cloud or network location where results are made available to the researcher — for example a OneDrive folder, a shared network drive, or an HPC project directory. It is separate from the [backup status](#backup-status) fields, which record internal copies for data safety.

The path is shown on the run detail page in the Backup Status card and is included in the [Slack notification](#slack-notification) message if set.

## Editing a run

Saving the edit form changes only the fields you changed. Values that can no longer be chosen from a list stay selected and are marked as not in the list:

- a release tag or commit that is missing from the fetched list
- a workflow that is no longer in the workflow list
- a CRISPR library that is no longer in the library list

If the list of tags cannot be loaded, the recorded tag also stays selected, without this mark.

The form shows the run date without its time. The time of day is kept unless you change the date.

## Backup status

Each run records which backup locations hold a copy, along with an optional storage path for each. Locations are configured in [Settings](settings.md).

The run detail page shows a check or cross for every configured location. Locations that have been removed from the config but were recorded on historical runs appear with a `(removed)` label — the data is preserved.

When you edit a run, these locations stay listed with the same label. They are kept when you save, unless you untick them. A stored path is also left as it is when the base path of its location has changed since, unless you edit it.

## Notes

The notes field supports full **Markdown** formatting — headings, bullet lists, numbered lists, code blocks (fenced and inline), bold/italic, links, blockquotes, and tables. Notes are rendered in the browser when viewing the run.

HTML in notes and in project and script descriptions is limited to formatting: scripts, forms, and custom styles are removed. If the rendering libraries cannot be loaded, for example without internet access, the text is shown as it was typed.

## Export

Every project, researcher, and group detail page has an **Export** dropdown. The generated file covers all workflow runs with these columns: Group, Researcher, Project, Run Date, Workflow, Tag, Status, Backup, Tags, Notes, Samples, Files.

| Format       | Use case                                                  |
| ------------ | --------------------------------------------------------- |
| **CSV**      | Import into Excel, R, or Python for further analysis      |
| **Markdown** | Paste into a lab notebook, grant report, or email to a PI |

## PDF report

Every run detail page has a **PDF Report** button that generates a single PDF covering that run, ready to archive or share. A logo is shown centered at the top of the report — configurable on the [Settings](settings.md#report-logo) page. The report includes:

- Run ID and date of run
- Tags
- Genome and genome release (if set)
- CRISPR library, with its genome and publication link (if set)
- Runtime (if recorded)
- Workflow GitHub URL
- Backup status (per configured location)
- Notes
- Linked samples
- Configuration (parsed from any uploaded config file)
- Mapping rates (if a mapping rates file has been uploaded), with the workflow's cutoff applied
- MAGeCK hits per comparison (enriched / depleted), and overlapping hits within the run and with other CRISPR screens from the same research group
- All attached PDF files, appended in full after the summary pages, each bookmarked by filename

## Filtering by workflow

A **Filter by workflow** row appears above the runs table when more than one workflow is present in the database. Click a workflow name to show only runs from that workflow; click **All** to clear the filter. The row only shows workflows that have at least one run recorded — it is not drawn from the full workflow registry.

## Filtering by mapping rate

A **Mapping rate** row appears when at least one run has any sample below that workflow's configured cutoff. Click **Below cutoff (N)** to show only those runs. The badge shows the total count. Workflows with no mapping rate file attached are excluded from this check entirely.

The cutoff per workflow is configured on the [Workflows](workflows.md) page (default: 60 %).

An orange warning banner confirms the active filter and provides a **clear filter** link.

## Filtering by duplicates

A **Duplicates** row appears above the runs table when at least two runs in the database are considered genuine duplicates of each other. Click **Possible duplicates (N)** to show only those runs so you can review and delete any that were submitted by mistake.

Two runs are flagged as duplicates when they share the same **project**, **workflow name**, and **calendar date**. They are excluded from duplicate flagging (i.e. treated as intentionally distinct) if:

- Both carry non-empty **short descriptions** that differ from each other, or
- Both have non-empty **sample sets** that differ from each other.

A red banner confirms the active filter. Click **clear filter** to return to the full list.

## Filtering by status

The runs list can be filtered to show only runs with a specific status. Click any segment of the **Status breakdown** donut on the [Dashboard](dashboard.md), or navigate directly:

```
/runs?status=completed
/runs?status=failed
/runs?status=running
/runs?status=pending
```

A dismissible banner at the top of the list shows the active status filter. Click **clear filter** to return to the full list.

You can combine a status filter with a tag filter:

```
/runs?status=failed&tag=RNA-seq
```

## Filtering by tag

Click one or more tags in the tag row above the runs table. With more than one tag, **Match** sets which runs are shown: **any (OR)** shows runs with at least one of the tags, **all (AND)** only runs with all of them. In a link, separate the tags with a comma:

```
/runs?tag=RNA-seq,pilot&tag_mode=and
```

## Filtering by date range

A **Date** row above the tag filter lets you narrow the list to runs within a specific period:

1. Enter a **from** date, a **to** date, or both, using the date pickers.
2. Click **Apply**.
3. A blue banner confirms the active date range. Click **clear filter** in the banner or **Clear dates** next to the pickers to remove it.

Date filters can be combined freely with status and tag filters. They are also preserved across sort column changes and pagination. You can link directly to a date-filtered view:

```
/runs?date_from=2025-01-01&date_to=2025-06-30
/runs?date_from=2025-06-01                     # from date only
/runs?date_to=2025-12-31&status=completed      # combined with status
```

The same `date_from` / `date_to` parameters are supported by the [REST API](api.md) `GET /api/runs` endpoint.

## Filtering by journal

Clicking a slice of the **Publications per Journal** doughnut on the [Statistics](stats.md) page applies a journal filter to the runs list. Only runs belonging to projects that were published in that journal are shown.

A green banner confirms the active filter. Click **clear filter** to return to the full list.

You can also link directly:

```
/runs?journal=Nature+Communications
```

## Batch operations

Select multiple runs on the runs list page and apply an action to all of them at once.

**How to use:**

1. Tick the checkbox on the left of one or more rows. A batch action bar appears above the table.
2. The bar shows how many runs are selected and offers four actions:

| Action          | How                                                                                       |
| --------------- | ----------------------------------------------------------------------------------------- |
| **Set Status**  | Choose a status from the dropdown and click **Set Status**                                |
| **Add Tag**     | Type or select a tag and click **Add Tag**                                                |
| **Mark Backup** | Choose a backup location and click **Mark Backup**                                        |
| **Remove Tags** | Click **Remove Tags** and confirm in the dialog — clears every tag from each selected run |

3. Click **Deselect all** to clear the selection without taking an action.

**Notes:**

- The **Select all** checkbox in the table header selects every run on the current page.
- **Add Tag** only adds the tag to runs that do not already have it; it also saves the tag to the global default list.
- **Mark Backup** records the location without a path. To add a path, edit the run individually.
- All batch actions are written to the [audit log](audit-log.md).
- Filters and sort order are preserved after a batch action.

## Slack notification

Once [Slack is configured](settings.md#slack-notifications), a green **Notify** button appears on every run detail page. Clicking it opens a compose page where you can review and edit a message before sending — useful for cases where the data needs to be checked before sharing with a researcher.

### Compose page

The compose page pre-fills a message in [Slack mrkdwn](https://api.slack.com/reference/surfaces/formatting) format containing:

- A @mention of the researcher (using their Slack user ID if set — see [Researcher Slack user ID](settings.md#researcher-slack-user-id))
- Project name, workflow name, and run ID
- Run status with an emoji indicator
- Workflow code URL (from the [workflow registry](workflows.md), if the workflow is registered)
- Workflow version/tag (if set)
- Short description (if set)
- Sample names from the parsed config file (if available)
- Shared storage path (if set)

All of this text is fully editable before sending.

### Attaching the PDF report

Ticking **Attach PDF report** posts the composed message as usual, then generates the run's [PDF report](#pdf-report) and uploads it as a threaded reply beneath that message. This requires the Slack bot token to have the `files:write` scope — see [Slack notifications](settings.md#slack-notifications). If the message sends but the PDF upload fails (e.g. missing scope), the message still goes through and the error is shown so you know the report wasn't attached.

### Channel name

The destination channel is automatically derived from the **research group name** — spaces become hyphens and the name is lowercased:

| Research group | Derived channel |
|---|---|
| James Nathan | `#james-nathan` |
| Nathan Lab (Cambridge) | `#nathan-lab-cambridge` |
| RNA-seq Core | `#rna-seq-core` |

The derived channel is shown in an editable field on the compose page, so you can correct it if the actual Slack channel name differs.

### Private channels

If the target channel is private, invite the bot from within Slack before sending:

```
/invite @NGS Tracker
```

### Audit log

Every message sent is written to the [audit log](audit-log.md) as a `CREATE SlackMessage` entry recording the channel name and run.

## Pagination

The runs list shows **50 runs per page**. When there are more than 50 runs, a page count (`Showing X–Y of Z`) appears below the page heading and Bootstrap pagination controls appear below the table.

The current page, sort column, sort direction, tag filter, and status filter are all preserved in pagination links — navigating between pages does not reset your filters or sort order.

The [REST API](api.md) has no pagination: `GET /api/runs` returns all matching runs at once.
