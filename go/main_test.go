package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestValidateTableID(t *testing.T) {
	got, err := validateTableID("my-proj.billing_ds.gcp_billing_export_resource_v1_012345_6789AB_CDEF01")
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if got != "my-proj.billing_ds.gcp_billing_export_resource_v1_012345_6789AB_CDEF01" {
		t.Fatalf("unexpected table ID: %s", got)
	}
	if _, err := validateTableID("my-proj.ds.table; DROP TABLE x"); err == nil {
		t.Fatal("expected error for invalid table ID")
	}
}

func TestSanitizeResourceName(t *testing.T) {
	cases := map[string]string{
		"prod-payments-core": "prod-payments-core",
		"dev-sandbox.test":   "dev-sandbox_test",
		"123-app":            "p_123-app",
	}
	for input, want := range cases {
		if got := sanitizeResourceName(input); got != want {
			t.Errorf("sanitizeResourceName(%q) = %q, want %q", input, got, want)
		}
	}
}

func TestCalculateBudget(t *testing.T) {
	tests := []struct {
		cost     float64
		wantUnit int
		wantZero bool
	}{
		{4500.50, 1501, false},
		{0.50, 1, false},
		{0.0, 1, true},
		{-25.0, 1, true},
	}
	for _, tc := range tests {
		gotUnit, gotZero := calculateBudget(tc.cost, 1)
		if gotUnit != tc.wantUnit || gotZero != tc.wantZero {
			t.Errorf("calculateBudget(%v, 1) = (%d, %v), want (%d, %v)",
				tc.cost, gotUnit, gotZero, tc.wantUnit, tc.wantZero)
		}
	}
}

func TestBuildBudgetsAndRenderTerraform(t *testing.T) {
	fixture := filepath.Join("..", "examples", "sample_billing_export.json")
	records, err := loadFromJSON(fixture)
	if err != nil {
		t.Fatalf("loadFromJSON failed: %v", err)
	}

	budgets, err := buildBudgets(records, 1)
	if err != nil {
		t.Fatalf("buildBudgets failed: %v", err)
	}
	if len(budgets) != 4 {
		t.Fatalf("expected 4 budgets (including zero-spend), got %d", len(budgets))
	}

	hcl := renderTerraform(budgets, "fixture.json")
	if strings.Contains(hcl, "all_updates_rule") || strings.Contains(hcl, "monitoring_notification_channels") {
		t.Error("rendered HCL should not contain notification config in v1")
	}
	mustContain := []string{
		`resource "google_billing_budget" "dev-sandbox_test"`,
		`projects               = ["projects/345678901234"]`,
		`calendar_period        = "MONTH"`,
		`units         = "1501"`,
	}
	for _, token := range mustContain {
		if !strings.Contains(hcl, token) {
			t.Errorf("rendered HCL missing %q", token)
		}
	}

	if got := strings.Count(hcl, "threshold_rules {"); got != 3*4+1 {
		t.Errorf("expected %d threshold_rules blocks, got %d", 3*4+1, got)
	}

	idleParts := strings.Split(hcl, `resource "google_billing_budget" "idle-free-tier"`)
	if len(idleParts) < 2 {
		t.Fatal("missing idle-free-tier resource")
	}
	idleBlock := strings.Split(idleParts[1], "}\n\nresource")[0]
	if got := strings.Count(idleBlock, "threshold_rules {"); got != 1 {
		t.Errorf("expected 1 threshold_rules block for idle-free-tier, got %d", got)
	}
	if strings.Contains(idleBlock, "FORECASTED_SPEND") {
		t.Error("idle-free-tier should not contain FORECASTED_SPEND threshold")
	}
}

func TestDeduplicatesSanitizedResourceNames(t *testing.T) {
	records := []ProjectSpend{
		{ProjectID: "app.one", ProjectNumber: "111", Currency: "USD", TotalNetCost: 300},
		{ProjectID: "app_one", ProjectNumber: "222", Currency: "USD", TotalNetCost: 300},
	}
	budgets, err := buildBudgets(records, 1)
	if err != nil {
		t.Fatalf("buildBudgets failed: %v", err)
	}
	if budgets[0].ResourceName != "app_one" || budgets[1].ResourceName != "app_one_222" {
		t.Fatalf("unexpected resource names: %s, %s", budgets[0].ResourceName, budgets[1].ResourceName)
	}
}

func TestLoadFromJSONMalformedAndNonArray(t *testing.T) {
	tmp := t.TempDir()
	badPath := filepath.Join(tmp, "bad.json")
	if err := os.WriteFile(badPath, []byte("{not valid json"), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := loadFromJSON(badPath); err == nil {
		t.Fatal("expected error for malformed JSON")
	}

	objPath := filepath.Join(tmp, "obj.json")
	if err := os.WriteFile(objPath, []byte(`{"project_id": "a"}`), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := loadFromJSON(objPath); err == nil {
		t.Fatal("expected error for non-array JSON")
	}
}

func TestLoadFromJSONSkipsMissingIdentifiersAndUppercasesCurrency(t *testing.T) {
	tmp := t.TempDir()
	path := filepath.Join(tmp, "partial.json")
	data := `[
		{"project_id": "no-number", "total_net_cost": 50},
		{"project_number": "999", "total_net_cost": 50},
		{"project_id": "valid-proj", "project_number": "123", "currency": "eur", "total_net_cost": 90}
	]`
	if err := os.WriteFile(path, []byte(data), 0o600); err != nil {
		t.Fatal(err)
	}

	records, err := loadFromJSON(path)
	if err != nil {
		t.Fatalf("loadFromJSON failed: %v", err)
	}
	if len(records) != 1 || records[0].ProjectID != "valid-proj" {
		t.Fatalf("unexpected records: %+v", records)
	}

	budgets, err := buildBudgets(records, 1)
	if err != nil {
		t.Fatalf("buildBudgets failed: %v", err)
	}
	hcl := renderTerraform(budgets, "partial.json")
	if !strings.Contains(hcl, `currency_code = "EUR"`) {
		t.Error("expected currency_code to be uppercased to EUR")
	}
}

func TestBuildBudgetsRejectsInvalidMinBudget(t *testing.T) {
	if _, err := buildBudgets(nil, 0); err == nil {
		t.Fatal("expected error for minBudget=0")
	}
	if _, err := buildBudgets(nil, -5); err == nil {
		t.Fatal("expected error for minBudget=-5")
	}
}

func TestRenderTerraformEmptyList(t *testing.T) {
	hcl := renderTerraform(nil, "empty.json")
	if !strings.Contains(hcl, "# No projects found.") {
		t.Error("expected empty comment in rendered HCL")
	}
	if strings.Contains(hcl, "resource ") {
		t.Error("did not expect any resource block for empty input")
	}
}

func TestLoadQueryMissingPlaceholder(t *testing.T) {
	tmp := t.TempDir()
	sqlFile := filepath.Join(tmp, "bad.sql")
	if err := os.WriteFile(sqlFile, []byte("SELECT 1 FROM some_table;"), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := loadQuery(sqlFile, "proj.ds.tbl"); err == nil {
		t.Fatal("expected error when SQL template is missing __TABLE_ID__")
	}
}
