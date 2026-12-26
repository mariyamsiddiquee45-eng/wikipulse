/* Generated from schemas/ by scripts/generate-types.mjs. Do not edit. */

export interface WikiPulseArticle {
  schema_version: 1;
  article: string;
  title: string;
  slug: string;
  url: string;
  description: string | null;
  extract: string | null;
  first_day: string;
  last_day: string;
  history: {
    d: string;
    v: number;
    s: boolean;
  }[];
  forecast?: {
    day: string;
    expected: number;
    lower: number;
    upper: number;
    surprise: boolean;
    drivers: {
      name: string;
      effect: number;
    }[];
  }[];
  spikes: {
    day: string;
    type: "Flash" | "Slow burn" | "Recurring" | "Always-on";
    z_score: number | null;
    score: number;
  }[];
}

export interface WikiPulseDay {
  schema_version: 1;
  day: string;
  /**
   * @maxItems 20
   */
  traffic?:
    | []
    | [
        {
          slug: string;
          title: string;
          views: number;
        }
      ]
    | [
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        }
      ]
    | [
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        }
      ]
    | [
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        }
      ]
    | [
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        }
      ]
    | [
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        }
      ]
    | [
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        }
      ]
    | [
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        }
      ]
    | [
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        }
      ]
    | [
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        }
      ]
    | [
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        }
      ]
    | [
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        }
      ]
    | [
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        }
      ]
    | [
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        }
      ]
    | [
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        }
      ]
    | [
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        }
      ]
    | [
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        }
      ]
    | [
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        }
      ]
    | [
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        }
      ]
    | [
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        },
        {
          slug: string;
          title: string;
          views: number;
        }
      ];
  surprises?: {
    title: string;
    slug: string;
    views: number;
    expected: number;
    upper: number;
  }[];
  events: {
    id: string;
    label: string;
    score: number;
    type: "Flash" | "Slow burn" | "Recurring" | "Always-on";
    /**
     * @minItems 1
     */
    members: [
      {
        article: string;
        title: string;
        slug: string;
        views: number;
        baseline: number | null;
        z_score: number | null;
        class_probability: number | null;
        type: "Flash" | "Slow burn" | "Recurring" | "Always-on";
        context?: {
          trigger: string;
          pattern: string;
          reason: string;
          url: string;
        };
        score: number;
      },
      ...{
        article: string;
        title: string;
        slug: string;
        views: number;
        baseline: number | null;
        z_score: number | null;
        class_probability: number | null;
        type: "Flash" | "Slow burn" | "Recurring" | "Always-on";
        context?: {
          trigger: string;
          pattern: string;
          reason: string;
          url: string;
        };
        score: number;
      }[]
    ];
    extract: {
      text: string | null;
      url: string;
      license: "CC BY-SA 4.0";
    };
  }[];
}

export interface WikiPulseManifest {
  schema_version: 1;
  generated_at: string;
  data_through: string | null;
  first_day: string | null;
  last_day: string | null;
  days: string[];
  counts: {
    [k: string]: number;
  };
  files: {
    path: string;
    sha256: string;
    bytes: number;
    gzip_bytes: number;
  }[];
}

export interface WikiPulseMethods {
  schema_version: 1;
  generated_at: string;
  labels: number;
  classes: string[];
  detector: {
    z_threshold: number;
    minimum_views: number;
  };
  classifier: {
    model: string;
    event_f1: number;
    macro_f1: number;
    brier: number;
    labels: number;
    generated_at: string;
    baselines?: {};
  } | null;
  forecast?: {
    selected: string;
    baseline: string;
    holdout_start: string;
    holdout_end: string;
    rows: number;
    expected_rows: number;
    lag_days: number;
    selected_mae: number;
    baseline_mae: number;
    coverage: number;
    mean_interval_width: number;
  };
  limitations: string[];
}

export interface WikiPulseModels {
  schema_version: 1;
  train_rows: number;
  train_articles: number;
  calibration_rows: number;
  features: string[];
  folds: {
    start: string;
    end: string;
    rows: number;
    articles: number;
    expected_rows: number;
    scores: Score[];
  }[];
  tiers: {
    name: string;
    rows: number;
    scores: Score[];
  }[];
  drivers: {
    name: string;
    effect: number;
  }[];
  coverage: number;
  width: number;
  detectors: {
    name: string;
    rows: number;
    peaks: number;
    precision: number;
    recall: number;
    false_alarm: number;
    average_precision: number;
  }[];
  misses: {
    article: string;
    day: string;
    actual: number;
    expected: number;
  }[];
  classifiers: {
    target: string;
    model: string;
    train: number;
    test: number;
    start: string;
    end: string;
    accuracy: number;
    majority: number;
    macro_f1: number;
    majority_f1: number;
    classes: {
      name: string;
      precision: number;
      recall: number;
      f1: number;
      support: number;
    }[];
  }[];
  timeline: {
    day: string;
    count: number;
  }[];
  events: number;
  grouped: number;
  stories: {
    id: string;
    label: string;
    day: string;
    size: number;
  }[];
}
export interface Score {
  name: string;
  mae: number;
  wape: number | null;
  rmse: number;
}

export interface WikiPulseSearchShard {
  schema_version: 1;
  prefix: string;
  articles: {
    slug: string;
    title: string;
    description: string | null;
    url: string;
    last_day: string;
  }[];
}

export interface WikiPulseStatus {
  schema_version: 1;
  last_run: string | null;
  ok: boolean;
  warnings: string[];
  data_through: string | null;
}
