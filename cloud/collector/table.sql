CREATE TABLE readings (
    timestamp_utc Utf8 NOT NULL,
    value_mg_dl Double NOT NULL,
    trend Int32 NOT NULL,
    PRIMARY KEY (timestamp_utc)
);
