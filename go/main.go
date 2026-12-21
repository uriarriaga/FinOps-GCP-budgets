package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"

	"cloud.google.com/go/bigquery"
	"google.golang.org/api/iterator"
)

const calendarPeriod = "MONTH"

var (
	tableIDPattern  = regexp.MustCompile(`^[A-Za-z0-9_:-]+\.[A-Za-z0-9_]+\.[A-Za-z0-9_]+$`)
	nonIdentPattern = regexp.MustCompile(`[^a-z0-9_-]+`)
)

// ProjectSpend represents 90-day net spend for a single GCP project.
type ProjectSpend struct {
	ProjectID     string  `json:"project_id" bigquery:"project_id"`
	ProjectNumber string  `json:"project_number" bigquery:"project_number"`
	ProjectName   string  `json:"project_name" bigquery:"project_name"`
	Currency      string  `json:"currency" bigquery:"currency"`
	TotalNetCost  float64 `json:"total_net_cost" bigquery:"total_net_cost"`
}

// BudgetSpec represents a calculated google_billing_budget resource.
type BudgetSpec struct {
	ResourceName  string
	ProjectID     string
	ProjectNumber string
	Currency      string
	Net90DCost    float64
	BudgetUnits   int
	IsZeroSpend   bool
}

func validateTableID(tableID string) (string, error) {
	cleaned := strings.Trim(strings.TrimSpace(tableID), "`")
	if !tableIDPattern.MatchString(cleaned) {
		return "", fmt.Errorf("invalid BigQuery table ID %q: expected project_id.dataset_id.table_id", tableID)
	}
	return cleaned, nil
}

func loadQuery(queryPath, tableID string) (string, error) {
	safeTable, err := validateTableID(tableID)
	if err != nil {
		return "", err
	}
	raw, err := os.ReadFile(queryPath)
	if err != nil {
		return "", fmt.Errorf("reading query file: %w", err)
	}
	template := string(raw)
	if !strings.Contains(template, "__TABLE_ID__") {
		return "", fmt.Errorf("SQL template %s is missing __TABLE_ID__ placeholder", queryPath)
	}
	return strings.ReplaceAll(template, "__TABLE_ID__", safeTable), nil
}

func fetchFromBigQuery(ctx context.Context, tableID, queryPath, billingProject string) ([]ProjectSpend, error) {
	sql, err := loadQuery(queryPath, tableID)
	if err != nil {
		return nil, err
	}
	if billingProject == "" {
		billingProject = bigquery.DetectProjectID
	}
	client, err := bigquery.NewClient(ctx, billingProject)
	if err != nil {
		return nil, fmt.Errorf("creating BigQuery client: %w", err)
	}
	defer client.Close()

	it, err := client.Query(sql).Read(ctx)
	if err != nil {
		return nil, fmt.Errorf("executing BigQuery query: %w", err)
	}

	var results []ProjectSpend
	for {
		var row ProjectSpend
		err := it.Next(&row)
		if errors.Is(err, iterator.Done) {
			break
		}
		if err != nil {
			return nil, fmt.Errorf("reading BigQuery row: %w", err)
		}
		if row.Currency == "" {
			row.Currency = "USD"
		}
		if row.ProjectName == "" {
			row.ProjectName = row.ProjectID
		}
		results = append(results, row)
	}
	return results, nil
}

func loadFromJSON(path string) ([]ProjectSpend, error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return nil, fmt.Errorf("reading JSON file: %w", err)
	}
	var records []ProjectSpend
	if err := json.Unmarshal(raw, &records); err != nil {
		return nil, fmt.Errorf("parsing JSON array: %w", err)
	}
	filtered := make([]ProjectSpend, 0, len(records))
	for _, r := range records {
		if r.ProjectID == "" || r.ProjectNumber == "" {
			continue
		}
		if r.Currency == "" {
			r.Currency = "USD"
		}
		if r.ProjectName == "" {
			r.ProjectName = r.ProjectID
		}
		filtered = append(filtered, r)
	}
	return filtered, nil
}

func sanitizeResourceName(projectID string) string {
	name := strings.Trim(nonIdentPattern.ReplaceAllString(strings.ToLower(projectID), "_"), "_")
	if name == "" {
		return "project"
	}
	if name[0] >= '0' && name[0] <= '9' {
		return "p_" + name
	}
	return name
}

func calculateBudget(totalNetCost90D float64, minBudget int) (int, bool) {
	if totalNetCost90D <= 0 {
		return minBudget, true
	}
	monthlyAvg := int(math.Ceil(totalNetCost90D / 3.0))
	if monthlyAvg < minBudget {
		return minBudget, false
	}
	return monthlyAvg, false
}

func buildBudgets(records []ProjectSpend, minBudget int) ([]BudgetSpec, error) {
	if minBudget < 1 {
		return nil, fmt.Errorf("min-budget must be >= 1, got %d", minBudget)
	}

	sorted := append([]ProjectSpend(nil), records...)
	sort.Slice(sorted, func(i, j int) bool {
		if sorted[i].ProjectID != sorted[j].ProjectID {
			return sorted[i].ProjectID < sorted[j].ProjectID
		}
		return sorted[i].ProjectNumber < sorted[j].ProjectNumber
	})

	usedNames := make(map[string]struct{}, len(sorted))
	budgets := make([]BudgetSpec, 0, len(sorted))

	for _, rec := range sorted {
		if rec.ProjectID == "" || rec.ProjectNumber == "" {
			continue
		}
		units, isZero := calculateBudget(rec.TotalNetCost, minBudget)

		resourceName := sanitizeResourceName(rec.ProjectID)
		if _, exists := usedNames[resourceName]; exists {
			resourceName = fmt.Sprintf("%s_%s", resourceName, rec.ProjectNumber)
		}
		usedNames[resourceName] = struct{}{}

		budgets = append(budgets, BudgetSpec{
			ResourceName:  resourceName,
			ProjectID:     rec.ProjectID,
			ProjectNumber: rec.ProjectNumber,
			Currency:      strings.ToUpper(rec.Currency),
			Net90DCost:    rec.TotalNetCost,
			BudgetUnits:   units,
			IsZeroSpend:   isZero,
		})
	}
	return budgets, nil
}

func escapeHCLString(value string) string {
	escaped := strings.ReplaceAll(value, `\`, `\\`)
	return strings.ReplaceAll(escaped, `"`, `\"`)
}

func renderTerraform(budgets []BudgetSpec, sourceLabel string) string {
	var b strings.Builder
	b.WriteString("# Code generated by FinOps-GCP-budgets (Go CLI). DO NOT EDIT MANUALLY.\n")
	fmt.Fprintf(&b, "# Source: %s\n", sourceLabel)
	fmt.Fprintf(&b, "# Calendar period: %s (monthly average from last 90 days of net spend)\n", calendarPeriod)
	b.WriteString("# Active projects: 50% actual, 90% actual, 100% actual, 100% forecast\n")
	b.WriteString("# Zero-spend projects: minimum budget with single 100% actual threshold\n\n")

	if len(budgets) == 0 {
		b.WriteString("# No projects found.\n")
		return b.String()
	}

	for _, spec := range budgets {
		pid := escapeHCLString(spec.ProjectID)
		pnum := escapeHCLString(spec.ProjectNumber)
		curr := escapeHCLString(spec.Currency)

		fmt.Fprintf(&b, "resource \"google_billing_budget\" \"%s\" {\n", spec.ResourceName)
		b.WriteString("  billing_account = var.billing_account_id\n")
		fmt.Fprintf(&b, "  display_name    = \"budget-%s\"\n\n", pid)
		b.WriteString("  budget_filter {\n")
		fmt.Fprintf(&b, "    projects               = [\"projects/%s\"]\n", pnum)
		fmt.Fprintf(&b, "    calendar_period        = \"%s\"\n", calendarPeriod)
		b.WriteString("    credit_types_treatment = \"INCLUDE_ALL_CREDITS\"\n")
		b.WriteString("  }\n\n")
		b.WriteString("  amount {\n")
		b.WriteString("    specified_amount {\n")
		fmt.Fprintf(&b, "      currency_code = \"%s\"\n", curr)
		fmt.Fprintf(&b, "      units         = \"%d\"\n", spec.BudgetUnits)
		b.WriteString("    }\n")
		b.WriteString("  }\n\n")

		if spec.IsZeroSpend {
			b.WriteString("  threshold_rules {\n")
			b.WriteString("    threshold_percent = 1.0\n")
			b.WriteString("    spend_basis       = \"CURRENT_SPEND\"\n")
			b.WriteString("  }\n")
		} else {
			b.WriteString("  threshold_rules {\n")
			b.WriteString("    threshold_percent = 0.5\n")
			b.WriteString("    spend_basis       = \"CURRENT_SPEND\"\n")
			b.WriteString("  }\n\n")
			b.WriteString("  threshold_rules {\n")
			b.WriteString("    threshold_percent = 0.9\n")
			b.WriteString("    spend_basis       = \"CURRENT_SPEND\"\n")
			b.WriteString("  }\n\n")
			b.WriteString("  threshold_rules {\n")
			b.WriteString("    threshold_percent = 1.0\n")
			b.WriteString("    spend_basis       = \"CURRENT_SPEND\"\n")
			b.WriteString("  }\n\n")
			b.WriteString("  threshold_rules {\n")
			b.WriteString("    threshold_percent = 1.0\n")
			b.WriteString("    spend_basis       = \"FORECASTED_SPEND\"\n")
			b.WriteString("  }\n")
		}
		b.WriteString("}\n\n")
	}

	return strings.TrimRight(b.String(), "\n") + "\n"
}

func printSummary(budgets []BudgetSpec) {
	if len(budgets) == 0 {
		fmt.Println("No budgets generated.")
		return
	}
	fmt.Printf("%-32s %-15s %12s %12s %-12s\n", "PROJECT ID", "PROJECT #", "90D NET", "BUDGET", "THRESHOLDS")
	fmt.Println(strings.Repeat("-", 87))
	for _, spec := range budgets {
		budgetLabel := fmt.Sprintf("%d %s", spec.BudgetUnits, spec.Currency)
		thresholds := "4 (50/90/100/F)"
		if spec.IsZeroSpend {
			thresholds = "1 (100%)"
		}
		fmt.Printf("%-32s %-15s %12.2f %12s %-12s\n",
			spec.ProjectID, spec.ProjectNumber, spec.Net90DCost, budgetLabel, thresholds)
	}
}

func main() {
	table := flag.String("table", "", "Full BigQuery detailed billing export table ID (project.dataset.gcp_billing_export_resource_v1_*).")
	inputJSON := flag.String("input-json", "", "Path to a JSON array of project spend records (offline mode).")
	queryFile := flag.String("query-file", filepath.Join("..", "queries", "last_90d_spend.sql"), "Path to BigQuery SQL template.")
	billingProject := flag.String("billing-project", "", "Optional GCP project ID used to run the BigQuery query job.")
	minBudget := flag.Int("min-budget", 1, "Minimum budget floor in integer currency units (also used for zero-spend projects).")
	output := flag.String("output", filepath.Join("..", "terraform", "budgets.tf"), "Output Terraform file path.")
	dryRun := flag.Bool("dry-run", false, "Print summary table without writing the output Terraform file.")
	flag.Parse()

	if (*table == "" && *inputJSON == "") || (*table != "" && *inputJSON != "") {
		fmt.Fprintln(os.Stderr, "Error: provide exactly one of --table or --input-json.")
		flag.Usage()
		os.Exit(2)
	}

	var (
		records     []ProjectSpend
		sourceLabel string
		err         error
	)

	if *inputJSON != "" {
		records, err = loadFromJSON(*inputJSON)
		sourceLabel = *inputJSON
	} else {
		sourceLabel, err = validateTableID(*table)
		if err == nil {
			records, err = fetchFromBigQuery(context.Background(), sourceLabel, *queryFile, *billingProject)
		}
	}
	if err != nil {
		fmt.Fprintf(os.Stderr, "Error: %v\n", err)
		os.Exit(1)
	}

	budgets, err := buildBudgets(records, *minBudget)
	if err != nil {
		fmt.Fprintf(os.Stderr, "Error: %v\n", err)
		os.Exit(1)
	}

	printSummary(budgets)
	if *dryRun {
		return
	}

	rendered := renderTerraform(budgets, sourceLabel)
	if err := os.MkdirAll(filepath.Dir(*output), 0o755); err != nil {
		fmt.Fprintf(os.Stderr, "Error creating output directory: %v\n", err)
		os.Exit(1)
	}
	if err := os.WriteFile(*output, []byte(rendered), 0o644); err != nil {
		fmt.Fprintf(os.Stderr, "Error writing output file: %v\n", err)
		os.Exit(1)
	}
	fmt.Printf("\nWrote %d budget resource(s) to %s\n", len(budgets), *output)
}
