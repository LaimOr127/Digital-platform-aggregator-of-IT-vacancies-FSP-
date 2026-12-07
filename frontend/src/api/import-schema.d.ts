// Generated components from the pinned Package C OpenAPI contract (8acbafe).
export interface components {
    schemas: {
        /**
         * ExternalLoginIn
         * @description Вход без привязки и без выдачи прав импорта.
         */
        ExternalLoginIn: {
            /**
             * Provider
             * @description Ключ из серверного реестра провайдеров.
             */
            provider: string;
            /** Next */
            next?: string | null;
        };
        /** ExternalChallengeOut */
        ExternalChallengeOut: {
            /**
             * Operation Id
             * Format: uuid
             * @description Одноразовая операция с серверной привязкой цели.
             */
            operation_id: string;
            /**
             * Authorization Url
             * Format: uri
             * @description Адрес авторизации настроенного провайдера.
             */
            authorization_url: string;
        };
        /**
         * ErrorOut
         * @description Ответ с ошибкой: code — машинный код, message — текст для пользователя.
         */
        ErrorOut: {
            error: components["schemas"]["ErrorBody"];
        };
        /** ErrorBody */
        ErrorBody: {
            /** Code */
            code: string;
            /** Message */
            message: string;
            /** Details */
            details?: {
                [key: string]: unknown;
            }[] | null;
        };
        /**
         * ExternalProofIn
         * @description Код и state, полученные при возврате. Issuer и subject проверяет сервер.
         */
        ExternalProofIn: {
            /**
             * Operation Id
             * Format: uuid
             */
            operation_id: string;
            /** State */
            state: string;
            /** Code */
            code?: string | null;
            /** Error */
            error?: ("access_denied" | "provider_error") | null;
        };
        /** ExternalLoginOut */
        ExternalLoginOut: {
            /** Result */
            result: components["schemas"]["TokenOut"] | components["schemas"]["MfaChallengeOut"];
            /**
             * Next
             * @description Внутренний путь, проверенный для роли текущего аккаунта.
             */
            next: string;
        };
        /** TokenOut */
        TokenOut: {
            /** Access Token */
            access_token: string;
            /**
             * Token Type
             * @default bearer
             */
            token_type: string;
            /** Expires In */
            expires_in: number;
        };
        /**
         * MfaChallengeOut
         * @description Ответ на вход администратора: нужен код 2FA (mfa_token действует 5 минут).
         */
        MfaChallengeOut: {
            /**
             * Mfa Required
             * @default true
             */
            mfa_required: boolean;
            /** Mfa Token */
            mfa_token: string;
            /** Enrolled */
            enrolled: boolean;
        };
        /** ExternalFlowDeniedOut */
        ExternalFlowDeniedOut: {
            error: components["schemas"]["ExternalFlowDenied"];
        };
        /** ExternalFlowDenied */
        ExternalFlowDenied: {
            /**
             * Code
             * @constant
             */
            code: "external_authorization_denied";
            /**
             * Message
             * @default Внешняя авторизация отклонена
             * @constant
             */
            message: "Внешняя авторизация отклонена";
            /**
             * Next
             * @description Возврат только после проверки состояния операции.
             */
            next: string;
        };
        /** ExternalIdentityOut */
        ExternalIdentityOut: {
            /**
             * Identity Id
             * Format: uuid
             */
            identity_id: string;
            /** Provider */
            provider: string;
        };
        /** ExternalLinkStartIn */
        ExternalLinkStartIn: {
            /**
             * Provider
             * @description Ключ из серверного реестра провайдеров.
             */
            provider: string;
            /** Next */
            next?: string | null;
            /**
             * Current Password
             * Format: password
             */
            current_password: string;
        };
        /** ExternalLinkCompleteOut */
        ExternalLinkCompleteOut: {
            /**
             * Identity Id
             * Format: uuid
             */
            identity_id: string;
            /** Provider */
            provider: string;
            /** Next */
            next: string;
        };
        /** ImportGrantOut */
        ImportGrantOut: {
            /**
             * Grant Id
             * Format: uuid
             */
            grant_id: string;
            /** Provider */
            provider: string;
            /**
             * Scope
             * @constant
             */
            scope: "import_profile";
        };
        /** LocalImportGrantIn */
        LocalImportGrantIn: {
            /**
             * Provider
             * @enum {string}
             */
            provider: "file" | "fsp";
        };
        /** ExternalStartIn */
        ExternalStartIn: {
            /**
             * Provider
             * @description Ключ из серверного реестра провайдеров.
             */
            provider: string;
            /** Next */
            next?: string | null;
        };
        /** ImportGrantCompleteOut */
        ImportGrantCompleteOut: {
            /**
             * Grant Id
             * Format: uuid
             */
            grant_id: string;
            /** Provider */
            provider: string;
            /**
             * Scope
             * @constant
             */
            scope: "import_profile";
            /** Next */
            next: string;
        };
        /** ImportCapabilities */
        ImportCapabilities: {
            /** Sources */
            sources: components["schemas"]["ImportSourceCapability"][];
        };
        /** ImportSourceCapability */
        ImportSourceCapability: {
            /**
             * Kind
             * @enum {string}
             */
            kind: "file" | "fsp" | "hh" | "linkedin" | "indeed" | "boss_zhipin" | "zhaopin" | "51job";
            /**
             * Available
             * @description Можно запустить пакетный импорт в текущем аккаунте.
             */
            available: boolean;
            /** Formats */
            formats?: ("pdf" | "docx")[];
            /** Max Bytes */
            max_bytes?: number | null;
            /**
             * Action
             * @default none
             * @enum {string}
             */
            action: "upload_file" | "authorize" | "link_fsp" | "none";
            /**
             * Conditions
             * @description Условия источника для импорта собственного профиля.
             */
            conditions: ("own_file" | "local_import_consent" | "verified_fsp_link" | "registered_app_and_applicant_permission" | "separate_portability_product_and_region" | "ats_access_does_not_grant_profile_import" | "partner_access_and_format_unconfirmed" | "direct_access_and_export_unconfirmed")[];
            /**
             * Reason
             * @enum {string}
             */
            reason: "available" | "service_unavailable" | "not_linked" | "consent_required" | "integration_disabled" | "provider_access_unconfirmed";
        };
        /** ImportBatchIn */
        ImportBatchIn: {
            /** Items */
            items: components["schemas"]["ImportItemIn"][];
        };
        /** ImportItemIn */
        ImportItemIn: {
            /**
             * Item Id
             * Format: uuid
             * @description Стабильный ключ элемента, свой UUID на каждый файл.
             */
            item_id: string;
            /**
             * Kind
             * @enum {string}
             */
            kind: "file" | "fsp" | "hh" | "linkedin" | "indeed" | "boss_zhipin" | "zhaopin" | "51job";
            /**
             * Consent Id
             * @description Разрешение текущего пользователя, если его требует источник.
             */
            consent_id?: string | null;
        };
        /**
         * ImportBatchOut
         * @description Срез текущего профиля и уже полученных вариантов, включая частичный результат.
         */
        ImportBatchOut: {
            /**
             * Batch Id
             * Format: uuid
             */
            batch_id: string;
            /**
             * Base Profile Version
             * @description Версия профиля на момент создания пакета, если она сохранена.
             */
            base_profile_version?: string | null;
            /**
             * Profile Version
             * @description Текущая версия профиля при чтении.
             */
            profile_version: string;
            /** Batch Version */
            batch_version: string;
            /** Items */
            items: components["schemas"]["ImportItemOut"][];
            /** Fields */
            fields: components["schemas"]["ImportFieldOut"][];
        };
        /** ImportItemOut */
        ImportItemOut: {
            /**
             * Item Id
             * Format: uuid
             * @description Стабильный ключ элемента, свой UUID на каждый файл.
             */
            item_id: string;
            /**
             * Kind
             * @enum {string}
             */
            kind: "file" | "fsp" | "hh" | "linkedin" | "indeed" | "boss_zhipin" | "zhaopin" | "51job";
            /**
             * Consent Id
             * @description Разрешение текущего пользователя, если его требует источник.
             */
            consent_id?: string | null;
            /**
             * Attempt Id
             * Format: uuid
             */
            attempt_id: string;
            /**
             * State
             * @enum {string}
             */
            state: "awaiting_upload" | "queued" | "running" | "succeeded" | "failed" | "unavailable";
            /**
             * Phase
             * @enum {string}
             */
            phase: "waiting" | "reading" | "parsing" | "saving" | "finished";
            /**
             * Done
             * @description Фактически обработанные записи.
             */
            done: number;
            /** Total */
            total?: number | null;
            /**
             * Label
             * @description Безопасная подпись элемента для владельца.
             */
            label: string;
            /**
             * Next Action
             * @enum {string}
             */
            next_action: "upload_file" | "wait" | "retry" | "authorize" | "none";
            error: components["schemas"]["ImportSourceError"] | null;
        };
        /** ImportSourceError */
        ImportSourceError: {
            /**
             * Code
             * @enum {string}
             */
            code: "unavailable" | "invalid_file" | "consent_required" | "consent_revoked" | "not_linked" | "upstream_unavailable" | "rate_limited" | "processing_failed";
            /** Retryable */
            retryable: boolean;
        };
        /** ImportFieldOut */
        ImportFieldOut: {
            /** Field */
            field: ("full_name" | "title" | "about" | "work_formats" | "city" | "relocation" | "education" | "salary_min" | "salary_max" | "skills" | "custom_skills" | "experience_years" | "roles" | "soft_skills" | "contacts.email" | "contacts.phone" | "contacts.telegram") | ("grade" | "specialization");
            /** Locked */
            locked: boolean;
            /** Current Value */
            current_value: string | boolean | number | string[] | null;
            /** Current Source */
            current_source: ("file" | "fsp" | "hh" | "linkedin" | "indeed" | "boss_zhipin" | "zhaopin" | "51job") | "manual" | null;
            /** Current Updated At */
            current_updated_at: string | null;
            /** Variants */
            variants: components["schemas"]["ImportVariantOut"][];
        };
        /** ImportVariantOut */
        ImportVariantOut: {
            /**
             * Option Id
             * Format: uuid
             */
            option_id: string;
            /**
             * Item Id
             * Format: uuid
             * @description Источник в items этого пакета.
             */
            item_id: string;
            /** Value */
            value: string | boolean | number | string[];
            /**
             * Imported At
             * Format: date-time
             */
            imported_at: string;
            /** Source Updated At */
            source_updated_at: string | null;
        };
        /**
         * ImportConflictOut
         * @description Ничего не записано. GET исходного пакета возвращает актуальный срез для выбора.
         */
        ImportConflictOut: {
            /** Error */
            error: components["schemas"]["ProfileVersionConflict"] | components["schemas"]["BatchVersionConflict"] | components["schemas"]["ImportConflict"];
        };
        /** ProfileVersionConflict */
        ProfileVersionConflict: {
            /**
             * @description discriminator enum property added by openapi-typescript
             * @enum {string}
             */
            code: "profile_version_conflict";
            /** Message */
            message: string;
            /** Current Profile Version */
            current_profile_version: string;
        };
        /** BatchVersionConflict */
        BatchVersionConflict: {
            /**
             * @description discriminator enum property added by openapi-typescript
             * @enum {string}
             */
            code: "batch_version_conflict";
            /** Message */
            message: string;
            /** Current Batch Version */
            current_batch_version: string;
        };
        /** ImportConflict */
        ImportConflict: {
            /**
             * @description discriminator enum property added by openapi-typescript
             * @enum {string}
             */
            code: "file_content_conflict" | "idempotency_conflict" | "import_source_state_conflict" | "invalid_state" | "locked_field" | "stale_option";
            /** Message */
            message: string;
        };
        /** Body_uploadImportBatchFile */
        Body_uploadImportBatchFile: {
            /**
             * Expected Attempt Id
             * Format: uuid
             */
            expected_attempt_id: string;
            /**
             * File
             * @description Свой PDF/DOCX, до 5242880 байт.
             */
            file: string;
        };
        /** ImportRetryIn */
        ImportRetryIn: {
            /**
             * Expected Attempt Id
             * Format: uuid
             */
            expected_attempt_id: string;
        };
        /** ImportApplyIn */
        ImportApplyIn: {
            /** Expected Profile Version */
            expected_profile_version: string;
            /** Expected Batch Version */
            expected_batch_version: string;
            /**
             * Selections
             * @description Только варианты этого поля из этого пакета.
             */
            selections: components["schemas"]["ImportSelection"][];
        };
        /** ImportSelection */
        ImportSelection: {
            /** Field */
            field: ("full_name" | "title" | "about" | "work_formats" | "city" | "relocation" | "education" | "salary_min" | "salary_max" | "skills" | "custom_skills" | "experience_years" | "roles" | "soft_skills" | "contacts.email" | "contacts.phone" | "contacts.telegram") | ("grade" | "specialization");
            /**
             * Option Id
             * Format: uuid
             */
            option_id: string;
        };
        /**
         * ImportApplyOut
         * @description Квитанция сохранения. Тот же ключ и тело возвращают исходную квитанцию.
         */
        ImportApplyOut: {
            /**
             * Batch Id
             * Format: uuid
             */
            batch_id: string;
            /** Profile Version */
            profile_version: string;
            /** Changed Fields */
            changed_fields: (("full_name" | "title" | "about" | "work_formats" | "city" | "relocation" | "education" | "salary_min" | "salary_max" | "skills" | "custom_skills" | "experience_years" | "roles" | "soft_skills" | "contacts.email" | "contacts.phone" | "contacts.telegram") | ("grade" | "specialization"))[];
        };
    };
    responses: never;
    parameters: never;
    requestBodies: never;
    headers: never;
    pathItems: never;
}
