package main

import (
	"fmt"
	"math"
	"strings"
	"unicode"
	"unicode/utf8"
)

// OTA text is supplemental call evidence. It never enters the curated unit list.
func validOtaAlias(alias string) string {
	alias = strings.TrimSpace(alias)
	if !utf8.ValidString(alias) || utf8.RuneCountInString(alias) > 200 {
		return ""
	}
	for _, r := range alias {
		if unicode.IsControl(r) {
			return ""
		}
	}
	return alias
}

func migrateCallOtaAlias(db *Database) error {
	rows, err := db.Sql.Query(`SELECT cu."otaAlias" FROM "callUnits" AS cu WHERE 1 = 0`)
	if err == nil {
		return rows.Close()
	}
	_, err = db.Sql.Exec(`ALTER TABLE "callUnits" ADD COLUMN "otaAlias" varchar(200) NOT NULL DEFAULT ''`)
	if err != nil {
		return fmt.Errorf("call OTA alias migration: %w", err)
	}
	return nil
}

// Bind text only to an exact positive radio ID; never truncate a malformed UID.
func otaAliasForUnit(fields map[string]any, key string) string {
	ref, ok := fields[key].(float64)
	if !ok || ref <= 0 || ref > math.MaxUint32 || ref != math.Trunc(ref) {
		return ""
	}
	alias, _ := fields["otaAlias"].(string)
	return validOtaAlias(alias)
}
