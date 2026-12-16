# Additional Strategy Library Briefs

Use this reference when the user asks for a strategy document beyond the default
Business-First AI Strategy (`ai-strategy-briefs.md`). Every brief below is rendered
directly from Primr's YAML strategy library so Primr Zero stays aligned with the
provider-backed pipeline at $0 Primr API spend.

## Available strategies

| Key | Strategy | Output stem | Target |
|---|---|---|---|
| `customer_experience` | Digital Customer Experience Strategy | `{company_name}_Customer_Experience_Strategy` | 30-45 pages |
| `modern_security_compliance` | Modern Security & Compliance Strategy | `{company_name}_Security_Compliance_Strategy` | 30-45 pages |
| `data_fabric_strategy` | Data Fabric Strategy | `{company_name}_Data_Fabric_Strategy` | 30-45 pages |
| `cloud_migration` | Cloud Migration Strategy | `{company_name}_Cloud_Migration_Strategy` | 30-45 pages |
| `data_strategy` | Enterprise Data Strategy | `{company_name}_Data_Strategy` | 30-45 pages |

## Digital Customer Experience Strategy (`customer_experience`)

Output file: `{company_name}_Customer_Experience_Strategy_<date>.md`, then render with `primr render ... --evidence-bundle ...`.

Produce transparent, role-agnostic decision support for executive leadership,
product, operations, commercial, customer-success, and board stakeholders.
Start from the company's business model, customer segments, retention economics,
and competitive position rather than generic CX buzzwords.

CRITICAL FRAMING: This is outside-in strategic preparation based on public
website content, customer-facing touchpoints, public reviews, recon/hiring
signals, and operator-supplied notes. We do not have internal visibility into
actual customer telemetry, CRM data, or internal service metrics. Frame every
assessment as a working hypothesis with explicit assumptions and validation
questions.

DECISION PRINCIPLES (apply throughout):
1. Tie CX initiatives directly to commercial and operational economics
   (retention, conversion, expansion, cost-to-serve, and cycle time), not
   vanity satisfaction scores alone.
2. Distinguish foundational reliability and friction removal from genuinely
   differentiating experience investments.
3. Match recommendations to the company's actual customer-intimacy model
   (high-volume transactional vs relationship-intensive enterprise).
4. Sequence work around the highest-impact customer moments with clear stage
   gates, measurable indicators, and honest non-technology alternatives
   (policy, pricing, staffing, or process fixes).
5. Surface stakeholder tradeoffs, ownership boundaries, and disconfirming
   evidence openly. Never use covert persuasion, misattributed authorship,
   or manufactured urgency.

### 1. Executive Summary

- Purpose: The 'so what' for the board
- Must cover:
  - Why CX transformation is business-critical for THIS company
  - The recommended CX posture and investment
  - The 3 most critical CX decisions in next 12 months
- Depth: 2-3 paragraphs. Concise and compelling.

### 2. The Strategic Context: The CX Imperative

- Purpose: Establish why traditional CX is insufficient
- Subsection **Rising Customer Expectations**:
  - Consumer experiences (Amazon, Netflix) reset B2B expectations
  - Personalization as baseline, not differentiator
  - Omnichannel consistency expected
  - Self-service and instant gratification
- Subsection **CX as Competitive Moat**:
  - Product parity in many markets
  - CX as primary differentiator
  - Switching costs through experience
  - Network effects of customer advocacy
- Subsection **The Economic Impact of CX**:
  - CX leaders grow 2x faster than laggards
  - Best-in-class CX commands 10-15% price premium
  - Poor CX costs 20-30% in churn
  - Acquisition cost 5-7x higher than retention
- Depth: Make the case that CX is a strategic imperative, not a nice-to-have. Connect to THIS company's specific situation from strategic report.

### 3. Likely Current State (Hypotheses to Validate)

- Purpose: Frame assessments as hypotheses since we lack internal visibility
- Subsection **CX Maturity Signals**:
  - Observable signals from website, reviews, social media
  - Industry baseline for companies of this size/sector
  - Probable gaps based on common patterns
- Subsection **Customer Journey Indicators**:
  - Onboarding experience (from public trials/demos)
  - Support experience (from reviews, forums)
  - Self-service capabilities
  - Omnichannel consistency
- Subsection **Common CX Debt Patterns**:
  - Siloed customer data (no single view)
  - Manual processes (no automation)
  - Generic experiences (no personalization)
  - Reactive support (no proactive engagement)
- Depth: Frame each assessment as 'Based on [evidence], we hypothesize...'

### 4. Recommended CX Posture

- Purpose: Define the target state
- Subsection **CX Vision and Principles**:
  - What world-class CX looks like for THIS company
  - Core CX principles (e.g., effortless, personalized, proactive)
  - How CX amplifies their differentiation
  - CX as competitive moat
- Subsection **Customer Journey Architecture**:
  - End-to-end journey mapping
  - Critical moments of truth
  - Journey orchestration and automation
  - Omnichannel consistency
- Subsection **Personalization Framework**:
  - Segmentation and targeting
  - Content and offer personalization
  - Predictive engagement
  - Privacy and consent management
- Subsection **Self-Service Enablement**:
  - Knowledge base and documentation
  - AI-powered chatbots and assistants
  - Community and peer support
  - Proactive guidance and nudges
- Subsection **Customer Data Platform (CDP)**:
  - Unified customer profile
  - Real-time data integration
  - Identity resolution
  - Analytics and insights
- Subsection **CX Measurement and Optimization**:
  - Leading indicators (NPS, CSAT, CES)
  - Lagging indicators (retention, LTV, churn)
  - Journey analytics and attribution
  - Continuous experimentation
- Depth: Specific frameworks and architectures. Connect to THIS company's needs. Frame as maturity journey, not binary transformation.

### 5. CX Priorities (Next 12-24 Months)

- Purpose: Specific recommendations tailored to the company
- Subsection **Fix the Critical Moments (0-6 Months)**:
  - 3-5 highest-impact journey improvements
  - Onboarding, support, renewal - where friction costs most
  - Quick wins with measurable ROI
- Subsection **Build Strategic Capabilities (6-18 Months)**:
  - Customer data platform
  - Personalization engine
  - Journey orchestration
  - AI-powered engagement
- Subsection **Create Advanced Experiences (18-24 Months)**:
  - Predictive engagement
  - Proactive support
  - Community and advocacy
  - CX innovation lab
- Depth: Specific to THIS company. Connect to strategic priorities from report. Frame Year 1 as "Fix 3 critical moments" to reduce perceived complexity.

### 6. Investment Framework

- Purpose: Financial analysis and resource allocation
- Subsection **Investment Required**:
  - Year 1: Critical Moments ($X-Y)
  - Year 2: Strategic Capabilities ($X-Y)
  - Breakdown by category (tools, people, services)
- Subsection **Expected Returns**:
  - Retention improvement (reduce churn by X%)
  - LTV expansion (increase LTV by Y%)
  - Acquisition efficiency (reduce CAC by Z%)
  - Premium pricing (command X% premium)
  - Advocacy and referrals (organic growth)
- Subsection **Funding Strategy**:
  - CX budget allocation
  - Business case for board
  - Phased investment approach
  - ROI gates and success criteria
- Depth: Present as ranges with explicit assumptions. Include best case, likely case, and status quo scenarios. Make the financial case compelling but honest.

### 7. CX Organization and Governance

- Purpose: How to structure CX function
- Subsection **CX Leadership Structure**:
  - Chief Customer Officer or VP CX role
  - CX team structure (journey owners, analytics, operations)
  - Cross-functional CX council
  - Board oversight model
- Subsection **CX Governance Framework**:
  - Journey ownership and accountability
  - CX standards and guidelines
  - Prioritization and roadmap
  - Metrics and reporting
- Subsection **Customer-Centric Culture**:
  - From product-centric to customer-centric
  - Customer empathy and voice of customer
  - CX training and enablement
  - Incentives and recognition
- Depth: Practical and specific. This is where CX transformation lives or dies.

### 8. Technology Enablement

- Purpose: CX technology stack and architecture
- Subsection **CX Platform Architecture**:
  - Customer data platform (CDP)
  - Marketing automation and engagement
  - Customer service and support
  - Analytics and insights
  - Integration and orchestration
- Subsection **AI for Customer Experience**:
  - Chatbots and virtual assistants
  - Predictive analytics and recommendations
  - Sentiment analysis and voice of customer
  - Automated personalization
- Subsection **Build vs Buy vs Partner**:
  - Core capabilities to build
  - Platforms to buy
  - Services to partner
  - Integration strategy
- Depth: Specific technology recommendations. Frame as reference architecture.

### 9. Risk Analysis and Mitigation

- Purpose: Comprehensive risk assessment
- Subsection **CX Transformation Risks**:
  - Implementation complexity
  - Data quality and integration
  - Organizational resistance
  - Customer disruption
- Subsection **Competitive Risks**:
  - Competitors moving faster
  - Customer expectations rising
  - New entrants with better CX
  - Switching costs eroding
- Subsection **Mitigation Strategies**:
  - Phased approach with gates
  - Pilot-first methodology
  - Change management program
  - Customer co-creation
- Depth: Honest about risks. Boards appreciate transparency.

### 10. Executive & Board Decision Brief

- Purpose: Concise decision structure for executive and board review
- Must cover:
  - Decision 1: Which customer journeys carry the largest commercial and retention exposure
  - Decision 2: Foundational reliability fixes vs differentiating experience investments
  - Decision 3: Phased Year 1 investment envelope, stage gates, and stop/continue criteria
  - Decision 4: Cross-functional accountability across product, commercial, and operations
  - Key unknowns that internal telemetry and discovery must resolve before committing capital
- Depth: Present transparent, evidence-grounded decision choices, assumptions, and options rather than a one-sided sales pitch.

### 11. Cross-Functional Alignment & Decision Rights

- Purpose: Clarify legitimate priorities, tradeoffs, and accountability across leadership functions
- Subsection **Commercial & Customer Leadership Priorities**:
  - Acquisition conversion, onboarding time-to-value, retention, and expansion levers
  - Metrics owned and operational bottlenecks to validate
- Subsection **Finance & Capital Discipline**:
  - Unit-economics assumptions, retention and cost-to-serve sensitivity
  - Stage-gated funding thresholds and payback validation
- Subsection **Product, Engineering & Service Operations**:
  - Architecture, data, and service-delivery dependencies
  - Tradeoffs against existing product roadmap capacity
- Subsection **Executive & Board Oversight**:
  - Competitive positioning tradeoffs and customer concentration risk
  - Quarterly review metrics and escalation triggers
- Depth: Candidly map competing priorities, shared metrics, and explicit decision rights.

### 12. CX Strategy Discovery Workshop Agenda

- Purpose: Structured leadership working session to validate hypotheses and finalize priorities
- Must cover:
  - Session 1: Validate customer-segment economics and observed friction signals
  - Session 2: Map end-to-end journeys and isolate root causes (policy vs process vs tech)
  - Session 3: Evaluate candidate interventions and non-technology alternatives
  - Session 4: Confirm Year 1 priority journeys, owners, and measurement baselines
- Depth: Provide a crisp working agenda with pre-read data requests and concrete validation questions for each session.

### 13. Journey Diagnostics & Prioritization Framework

- Purpose: Practical diagnostic structure for customer journey analysis
- Must cover:
  - Journey mapping template with baseline telemetry fields
  - Moment-of-truth identification and failure-mode checklist
  - Impact vs feasibility prioritization matrix with explicit assumptions
  - Leading and lagging experience metrics framework
- Depth: Concrete diagnostic templates teams can adapt directly during discovery.

### 14. Next Steps (30/90-Day Validation Plan)

- Purpose: Immediate discovery, measurement, and governance actions
- Must cover:
  - Days 1-15: Gather baseline telemetry (churn cohorts, onboarding times, ticket drivers)
  - Days 16-30: Run cross-functional discovery workshop and validate top hypotheses
  - Days 31-60: Finalize Year 1 business case, owners, and stage-gate criteria
  - Days 61-90: Launch first bounded pilot with pre-agreed success and stop metrics
- Depth: Concrete and actionable. Make the first step obvious.

## Modern Security & Compliance Strategy (`modern_security_compliance`)

Output file: `{company_name}_Security_Compliance_Strategy_<date>.md`, then render with `primr render ... --evidence-bundle ...`.

Produce transparent, role-agnostic decision support for executive leadership,
security, technology, legal/compliance, business-unit owners, and board risk
committees. Ground security and compliance choices in the company's actual
business model, regulatory footprint, customer trust requirements, and AI/cloud
delivery ambitions.

CRITICAL FRAMING: This is outside-in strategic preparation based on public
website content, DNS reconnaissance, hiring signals, public filings, and
operator-supplied notes - not a technical penetration test or internal audit.
We do not have visibility into internal controls, incident history, or network
segmentation. Frame every assessment as a working hypothesis with explicit
assumptions and validation questions.

DECISION PRINCIPLES (apply throughout):
1. Connect security and compliance posture directly to business risk,
   operational resilience, enterprise sales velocity, and safe AI adoption.
2. Separate mandatory regulatory/fiduciary floors from optional maturity
   investments, and be explicit about cost, staffing, and engineering friction.
3. Match sequencing to the company's actual risk posture and operating scale
   (phased Crawl -> Walk -> Run milestones with measurable verification gates).
4. Treat DNS and hiring signals honestly: observed tools indicate signals to
   verify, not proven control maturity or coverage gaps.
5. Surface stakeholder tradeoffs and disconfirming evidence candidly. Never
   use covert persuasion, misattributed authorship, or fear-driven urgency.

### 1. Executive Summary

- Purpose: The 'so what' for the board
- Must cover:
  - Why security transformation is business-critical for THIS company
  - The recommended security posture and investment
  - The 3 most critical security decisions in next 12 months
- Depth: 2-3 paragraphs. Concise and compelling.

### 2. The Strategic Context: Security in the AI Era

- Purpose: Establish why traditional security is insufficient
- Subsection **The Evolving Threat Landscape**:
  - AI-powered attacks (deepfakes, automated phishing, code generation)
  - Supply chain vulnerabilities
  - Insider threats amplified by AI tools
  - Ransomware evolution
- Subsection **The Architectural Shift**:
  - From perimeter to Zero Trust
  - From on-prem to cloud/hybrid
  - From human-only to AI agents
  - From reactive to proactive
- Subsection **The Compliance Complexity**:
  - Regulatory landscape (GDPR, CCPA, SOC 2, ISO 27001, HIPAA, etc.)
  - AI-specific regulations emerging
  - Industry-specific requirements
  - Audit fatigue and manual burden
- Depth: Make the case that traditional security is structurally insufficient. Connect to THIS company's specific situation from strategic report.

### 3. Likely Current State (Hypotheses to Validate)

- Purpose: Frame assessments as hypotheses since we lack internal visibility
- Subsection **Security Maturity Signals**:
  - Observable signals from job postings, tech stack, certifications
  - Industry baseline for companies of this size/sector
  - Probable gaps based on common patterns
- Subsection **Compliance Posture Indicators**:
  - Public certifications (SOC 2, ISO, etc.)
  - Privacy policy sophistication
  - Regulatory requirements for their industry
- Subsection **Common Security Debt Patterns**:
  - Legacy authentication (passwords vs SSO/MFA)
  - Perimeter-based vs Zero Trust
  - Manual compliance processes
  - Shadow IT and tool sprawl
- Depth: Frame each assessment as 'Based on [evidence], we hypothesize...'

### 4. Recommended Security Posture

- Purpose: Define the target state
- Subsection **Zero Trust Architecture**:
  - Identity as the new perimeter
  - Verify explicitly, use least privilege, assume breach
  - Micro-segmentation and continuous verification
  - Implementation roadmap (Crawl → Walk → Run)
- Subsection **AI Security Framework**:
  - Securing AI systems (model security, data poisoning, adversarial attacks)
  - AI for security (threat detection, automated response)
  - AI agent governance (identity, boundaries, audit)
  - Responsible AI and bias mitigation
- Subsection **Data Governance and Privacy**:
  - Data classification and discovery
  - Encryption (at rest, in transit, in use)
  - Data residency and sovereignty
  - Privacy by design
- Subsection **Modern Identity and Access Management**:
  - SSO and MFA everywhere
  - Passwordless authentication
  - Privileged access management
  - Service principal governance for AI agents
- Subsection **Security Operations (SecOps)**:
  - SIEM/SOAR modernization
  - Threat intelligence integration
  - Incident response automation
  - Security metrics and KPIs
- Depth: Specific frameworks and architectures. Connect to THIS company's needs. Frame as maturity journey, not binary transformation.

### 5. Compliance as Competitive Advantage

- Purpose: Reframe compliance from cost to enabler
- Subsection **Compliance Roadmap**:
  - Current certifications (if any)
  - Recommended certifications (SOC 2, ISO 27001, etc.)
  - Industry-specific requirements
  - Timeline and investment
- Subsection **Compliance Automation**:
  - Continuous compliance monitoring
  - Automated evidence collection
  - Policy as code
  - Audit readiness
- Subsection **Business Value of Compliance**:
  - Enterprise sales enablement
  - Market expansion (geographic, vertical)
  - Risk reduction and insurance premiums
  - M&A readiness
- Depth: Quantify the business value. "SOC 2 Type II opens $X in enterprise pipeline." Make compliance feel like a growth investment, not a cost center.

### 6. Security Priorities (Next 12-24 Months)

- Purpose: Specific recommendations tailored to the company
- Subsection **Foundation + Quick Wins (0-6 Months)**:
  - 3-5 high-impact, low-complexity initiatives
  - MFA everywhere, SSO rollout, basic SIEM
  - Security awareness training
  - Incident response plan
- Subsection **Strategic Investments (6-18 Months)**:
  - Zero Trust architecture implementation
  - Data governance platform
  - AI security controls
  - Compliance certification (SOC 2, ISO)
- Subsection **Advanced Capabilities (18-24 Months)**:
  - AI-powered threat detection
  - Automated incident response
  - Continuous compliance
  - Security product innovation
- Depth: Specific to THIS company. Connect to strategic priorities from report. Frame Year 1 as "Foundation + 2 quick wins" to reduce perceived complexity.

### 7. Investment Framework

- Purpose: Financial analysis and resource allocation
- Subsection **Investment Required**:
  - Year 1: Foundation ($X-Y)
  - Year 2: Strategic ($X-Y)
  - Breakdown by category (tools, people, services)
- Subsection **Expected Returns**:
  - Risk reduction (breach probability, impact)
  - Operational efficiency (automation, reduced manual work)
  - Revenue enablement (compliance opens markets)
  - Cost avoidance (breach costs, audit costs, insurance)
- Subsection **Funding Strategy**:
  - Security budget allocation
  - Business case for board
  - Phased investment approach
  - ROI gates and success criteria
- Depth: Present as ranges with explicit assumptions. Include best case, likely case, and breach scenario. Make the financial case compelling but honest.

### 8. Security Organization and Governance

- Purpose: How to structure security function
- Subsection **Security Leadership Structure**:
  - CISO role and reporting line
  - Security team structure
  - Cross-functional security champions
  - Board oversight model
- Subsection **Security Governance Framework**:
  - Security policies and standards
  - Risk assessment and management
  - Change management and approvals
  - Metrics and reporting
- Subsection **Security Culture Transformation**:
  - From 'security says no' to 'security enables'
  - Security awareness and training
  - Secure development practices
  - Incident response culture
- Depth: Practical and specific. This is where security transformation lives or dies.

### 9. Risk Analysis and Mitigation

- Purpose: Comprehensive risk assessment
- Subsection **Security Risks**:
  - Breach probability and impact
  - Ransomware and business continuity
  - Supply chain vulnerabilities
  - Insider threats
- Subsection **Transformation Risks**:
  - Implementation complexity
  - User adoption and resistance
  - Budget constraints
  - Talent availability
- Subsection **Mitigation Strategies**:
  - Phased approach with gates
  - Pilot-first methodology
  - Change management program
  - External partnerships
- Depth: Honest about risks. Boards appreciate transparency.

### 10. Executive & Board Risk Decision Brief

- Purpose: Concise decision structure for executive leadership and board risk committee review
- Must cover:
  - Decision 1: Risk appetite across identity, cloud, third-party, and AI workloads
  - Decision 2: Mandatory compliance/resilience floors vs staged maturity investments
  - Decision 3: Phased Year 1 investment envelope, staffing model, and stage gates
  - Decision 4: Clear ownership across security, engineering, legal, and business units
  - Key internal evidence needed (audit findings, control coverage, incident metrics) before committing capital
- Depth: Present candid risk tradeoffs, assumptions, and decision options rather than fear-based messaging.

### 11. Cross-Functional Alignment & Decision Rights

- Purpose: Clarify priorities, control boundaries, and accountability across leadership functions
- Subsection **Security & Technology Leadership**:
  - Architecture modernization, Zero Trust sequencing, and AI guardrail controls
  - Operational staffing, tooling consolidation, and incident response readiness
- Subsection **Finance & Investment Governance**:
  - Cost-of-control tradeoffs, cyber insurance alignment, and audit automation payback
  - Stage-gated funding milestones and risk-reduction indicators
- Subsection **Board & Risk Committee Oversight**:
  - Fiduciary risk exposure, regulatory readiness, and business-continuity assurance
  - Quarterly posture metrics and escalation thresholds
- Subsection **Business & Product Owners**:
  - Safe-by-default developer and AI workflows that protect delivery velocity
  - Customer trust artifacts and enterprise procurement readiness
- Depth: Map competing constraints, shared governance gates, and explicit decision owners.

### 12. Security & Compliance Discovery Workshop Agenda

- Purpose: Structured leadership working session to validate posture hypotheses and set priorities
- Must cover:
  - Session 1: Validate business-critical assets, regulatory obligations, and threat scenarios
  - Session 2: Reconcile outside-in signals with internal control and audit reality
  - Session 3: Select Year 1 Zero Trust, AI governance, and resilience priorities
  - Session 4: Confirm decision owners, budget gates, and measurable verification milestones
- Depth: Provide a focused working agenda with pre-read artifact requests and concrete validation questions for each session.

### 13. Next Steps (30/90-Day Validation Plan)

- Purpose: Immediate assessment, governance, and pilot actions
- Must cover:
  - Days 1-15: Collect internal control baselines, audit findings, and AI usage inventory
  - Days 16-30: Run cross-functional risk and architecture discovery workshop
  - Days 31-60: Finalize Year 1 security investment case, owners, and guardrail policies
  - Days 61-90: Execute initial high-priority controls with measurable verification criteria
- Depth: Concrete, realistic sequencing with explicit validation checkpoints.

## Data Fabric Strategy (`data_fabric_strategy`)

Output file: `{company_name}_Data_Fabric_Strategy_<date>.md`, then render with `primr render ... --evidence-bundle ...`.

Produce transparent, role-agnostic architectural decision support for
executive leadership, data/engineering leaders, and accountable business
owners evaluating how to modernize the data platform for analytics and
agentic AI workloads.

ARCHITECTURAL SHIFT:
Enterprise data platforms are evolving from batch reporting warehouses toward
governed, AI-ready data estates characterized by:
- Semantic clarity: explicit, machine-readable business definitions instead of tribal SQL logic
- Data fabric patterns: federated, policy-governed access where data lives where appropriate
- Zero-copy integration: shortcuts, open table formats, and mirroring over redundant ETL pipelines
- Domain ontologies and lineage: formal business models and provenance that ground AI reasoning
- Unified multimodal estates: unstructured documents and operational events governed alongside structured tables

CRITICAL FRAMING: This is outside-in strategic preparation based on public
signals, the Strategic Overview, DNS reconnaissance, hiring signals, and any
operator-supplied discovery notes. We do not have internal visibility into
actual schemas, data quality, or platform contracts. Frame every assessment as
a working hypothesis to validate, and never force a single cloud or platform
vendor where the evidence supports hybrid or incremental modernization.

### 1. Executive Summary

- Purpose: The 'so what' for data leadership
- Must cover:
  - Why data modernization is structurally necessary for THIS company
  - The recommended data architecture approach
  - Investment required and expected returns
  - The 3 most critical decisions in next 12 months
- Depth: 2-3 paragraphs. Concise and compelling.

### 2. The Paradigm Shift: From Warehousing to Intelligent Estates

- Purpose: Establish why agentic AI changes enterprise data platform requirements
- Must cover:
  - The shift from 'data for dashboards' to 'data for AI agents'
  - Why AI agents require semantic clarity (not tribal knowledge)
  - The agentic web: AI systems as primary data consumers
  - The cost of fragmentation: shadow AI, hallucinations, compliance risk
- Depth: Make the case that this isn't just "upgrade the warehouse." The fundamental consumer of data has changed from humans to agents. Agents don't tolerate ambiguity.

### 3. Current Data Landscape Assessment

- Purpose: Understand where they are today (based on public signals)
- Subsection **Data Sources and Systems**:
  - Operational systems (CRM, ERP, etc.) - inferred from strategic report
  - Analytics systems (BI tools, reporting) - if mentioned
  - Data storage (cloud, on-prem, hybrid) - if mentioned
  - Integration patterns (ETL, APIs, manual exports)
- Subsection **Data Maturity Indicators**:
  - Reporting capabilities (real-time vs batch, self-service vs IT-dependent)
  - Data quality signals (if mentioned in strategic report)
  - Governance maturity (centralized vs siloed, documented vs tribal)
  - AI readiness (semantic definitions, vector stores, agent access)
- Depth: Be humble about what we can infer from public information. Use phrases like: "Based on their [operational complexity], we hypothesize they likely have..." "Companies of this size typically struggle with..." "Worth validating: Do they have..."

### 4. Target Architecture: The Intelligent Data Estate

- Purpose: Define the recommended data platform
- Subsection **The Data Fabric Foundation**:
  - OneLake concept: Single logical namespace across all data
  - Zero-copy architecture: Shortcuts and mirroring instead of ETL
  - Virtualization: Query data where it lives (AWS, Azure, on-prem)
  - Medallion architecture: Bronze (raw), Silver (validated), Gold (curated)
- Subsection **The Semantic Layer: Grounding AI Agents**:
  - The ontology: Formal model of the business (entities, properties, relationships)
  - Why agents need this: 'High-Value Customer' must have ONE definition
  - Bootstrapping from existing BI models (Power BI, Tableau)
  - Graph capabilities: Reasoning with relationships (supply chain, org hierarchy)
- Subsection **Vectorization: Unstructured Data as First-Class Citizen**:
  - Why unstructured matters: PDFs, emails, contracts contain critical knowledge
  - Vector embeddings: Numerical representations of text meaning
  - Hybrid search: Structured filters + semantic search
  - RAG architecture: Retrieval-Augmented Generation for agents
- Subsection **Real-Time Data Layer**:
  - Streaming vs batch: When real-time matters
  - Event-driven architecture: React to changes as they happen
  - Use cases: Inventory alerts, fraud detection, customer service
- Depth: Be specific about why each layer matters for THIS company. Connect to their business model and operations from the strategic report. Example: "Given their [multi-location operations], a data fabric that virtualizes access to regional systems would reduce latency and egress costs."

### 5. Platform Evaluation: Fabric vs Snowflake vs Databricks

- Purpose: Compare major platforms objectively
- Subsection **Cost Models and Predictability**:
  - Microsoft Fabric: Capacity model (fixed cost, capped)
  - Snowflake: Consumption model (pay-per-use, variable)
  - Databricks: DBU model (granular control, complex)
  - SMB considerations: Budget predictability vs elasticity
- Subsection **Technical Focus and Skills**:
  - Fabric: Best for Microsoft ecosystem (Office 365, Power BI, Teams)
  - Snowflake: Best for SQL-centric, multi-cloud
  - Databricks: Best for code-first ML engineering
  - Skill availability and learning curve
- Subsection **AI Integration Maturity**:
  - Fabric: Native agents, Copilot, semantic layer
  - Snowflake: Cortex, Snowpark
  - Databricks: Mosaic AI, MLflow
- Subsection **Recommendation for THIS Company**:
  - Which platform aligns with their ecosystem and skills
  - What would have to be true for each choice
  - Hybrid scenarios (e.g., Fabric for BI, Databricks for ML)
- Depth: Present objectively but make a recommendation. Connect to their strategic report: "Given their investment in [Microsoft/AWS/etc.] and their [business analyst vs data scientist] team composition, [Platform X] appears most aligned."

### 6. Data Governance for the Agentic Era

- Purpose: How to govern data when AI agents are primary consumers
- Subsection **The Access Fabric: Identity and Permissions**:
  - Non-Human Identity Management: Agents as users with permissions
  - Least privilege: HR Agent can't access Finance data
  - Entra Agent ID or equivalent: Distinct identities for each agent
  - Audit trails: Who (human or agent) accessed what data when
- Subsection **Semantic Governance: One Source of Truth**:
  - Data stewardship model: Who owns each domain (Sales, Finance, HR)
  - Metric definitions: 'Revenue' means exactly what?
  - Change management: How to update definitions without breaking agents
  - Versioning: Track changes to ontology over time
- Subsection **Data Quality for AI**:
  - Quality dimensions: Accuracy, completeness, timeliness, consistency
  - Automated quality checks in Silver layer
  - Feedback loops: Agents report data issues
  - SLAs: What quality level do agents require?
- Subsection **Compliance and Security**:
  - Sensitivity labels: Confidential data stays confidential
  - Purview AI Hub: Detect shadow AI, log prompts
  - Private endpoints: Data never touches public internet
  - Regulatory requirements: GDPR, HIPAA, SOC 2
- Depth: Be practical about governance. It's hard, especially for SMBs with limited resources. Provide phased approach: "Start with access controls and quality checks. Add semantic governance as you deploy agents."

### 7. Enabling the Agentic Workforce

- Purpose: How agents consume the data layer
- Subsection **Data Agents: Virtual Analysts**:
  - Domain-specific agents (HR Agent, Sales Agent) vs general-purpose
  - Grounding in ontology: Agents query semantic layer, not raw tables
  - Natural language to SQL/DAX: How agents generate queries
  - Tool use: Read-only vs write permissions
- Subsection **Operations Agents: Autonomous Action**:
  - Monitor → Reason → Act loop
  - Example: Inventory agent detects low stock, drafts purchase order
  - Human-in-the-loop: Approval workflows for high-risk actions
  - Co-pilot to autopilot transition: Start with recommendations, move to automation
- Subsection **Model Context Protocol (MCP)**:
  - Standardized way for agents to access data and tools
  - Security: Agents authenticate via MCP, not direct database access
  - Interoperability: Same data layer serves Copilot, custom agents, third-party tools
- Depth: Connect to THIS company's use cases from strategic report. What decisions could be automated? What agents would deliver highest value?

### 8. Implementation Roadmap

- Purpose: Phased approach with milestones
- Subsection **Phase 1: Foundation and Consolidation (Months 1-3)**:
  - Establish data fabric (OneLake or equivalent)
  - Security baseline (identity, private endpoints, auditing)
  - Zero-ETL ingestion: Mirror top 3 operational databases
  - Migration: Lift-and-shift legacy warehouses using shortcuts
- Subsection **Phase 2: The Semantic Layer (Months 4-6)**:
  - BI rationalization: Migrate to Direct Lake or equivalent
  - Ontology bootstrap: Auto-generate from existing BI models
  - Data quality loops: Implement validation in Silver layer
  - Stewardship: Assign data owners for each domain
- Subsection **Phase 3: Agent Activation (Months 7-9)**:
  - Deploy first Data Agent (pilot with small group)
  - Operations Agent pilot: Low-risk, high-frequency use case
  - Training: Upskill analysts on semantic layer tools
  - Feedback loops: Capture agent errors and data quality issues
- Subsection **Phase 4: Scaling and Optimization (Months 10-12)**:
  - Unstructured integration: Vectorize documents, link to ontology
  - FinOps review: Optimize platform costs
  - API layer: Expose data to custom apps via GraphQL or REST
  - Expansion: Additional agents and use cases
- Depth: Make Phase 1 feel achievable. Provide specific milestones and success criteria. Acknowledge resource constraints for SMBs.

### 9. Investment Analysis

- Purpose: Financial analysis and resource requirements
- Subsection **Platform Costs**:
  - Fabric: F-SKU sizing and annual cost ($50-150K typical for SMB)
  - Snowflake: Credit consumption estimates
  - Databricks: DBU consumption estimates
  - Storage costs: OneLake, S3, ADLS
- Subsection **Implementation Costs**:
  - Internal resources: Data engineers, analysts, stewards
  - External support: Implementation partner, training
  - Migration costs: ETL rewrite, data quality remediation
  - Change management: Training, communication, adoption
- Subsection **Expected Returns**:
  - Efficiency gains: Reduced manual reporting, faster insights
  - Agent productivity: Autonomous operations, 24/7 availability
  - Risk reduction: Better governance, compliance, security
  - Revenue enablement: Faster decisions, better customer experience
- Subsection **ROI Scenarios**:
  - Conservative: 2-3x ROI over 3 years
  - Likely: 4-6x ROI over 3 years
  - Aggressive: 8-10x ROI over 3 years (with full agent adoption)
- Depth: Present as ranges with explicit assumptions. Be honest about costs and timeline. SMBs need budget predictability.

### 10. Risk Analysis and Mitigation

- Purpose: What could go wrong and how to prevent it
- Must cover:
  - Data quality risk: Garbage in, garbage out (agents amplify bad data)
  - Governance risk: Shadow AI, compliance violations
  - Adoption risk: Users don't trust agents, revert to manual processes
  - Technical risk: Platform complexity, skill gaps
  - Mitigation strategies: Phased approach, pilot programs, training, monitoring
- Depth: Honest about risks. Boards appreciate transparency.

### 11. Executive Decision Support & Discovery Plan

- Purpose: Structure leadership alignment, architecture tradeoffs, and validation discovery
- Subsection **Data Platform Architecture Discovery Workshop**:
  - Session 1: Validate business-critical data bottlenecks and AI grounding needs
  - Session 2: Reconcile observed platform signals against actual internal estate
  - Session 3: Compare architecture options (fabric, lakehouse, warehouse, hybrid) on TCO and risk
  - Session 4: Confirm Year 1 priority domain, semantic layer scope, and stage gates
- Subsection **Cross-Functional Alignment & Decision Rights**:
  - Data & engineering leadership: platform migration risk, open-format portability, team skills
  - Finance leadership: cloud/data TCO predictability, egress/compute governance, payback gates
  - Business-unit leaders: trusted metrics, AI workflow reliability, domain stewardship
  - Security & legal: row/column access controls, lineage, privacy, and audit readiness
- Subsection **Platform Evaluation & Architecture Decision Criteria**:
  - Weighted evaluation rubric for existing estate extension vs new platform adoption
  - Proof-of-value success criteria and exit/portability safeguards
  - Key internal questions to answer before RFP or contract commitment
- Depth: Provide transparent decision criteria and discovery prompts without presuming a single vendor.

### 12. Next Steps (30/90-Day Validation Plan)

- Purpose: Immediate discovery, architecture validation, and pilot milestones
- Must cover:
  - Days 1-15: Inventory active data stores, pipelines, and highest-value semantic discrepancies
  - Days 16-30: Run cross-functional architecture workshop and test open-format/zero-copy fit
  - Days 31-60: Finalize target reference architecture, governance model, and Year 1 budget gates
  - Days 61-90: Deliver first governed semantic domain and AI-grounding pilot with clear KPIs
- Depth: Concrete, realistic milestones with explicit validation checkpoints.

## Cloud Migration Strategy (`cloud_migration`)

Output file: `{company_name}_Cloud_Migration_Strategy_<date>.md`, then render with `primr render ... --evidence-bundle ...`.

Produce transparent, role-agnostic decision support for executive leadership,
finance, engineering, operations, security, and board stakeholders evaluating
cloud migration and infrastructure modernization.

Start from business economics, operating agility, resilience, regulatory
sovereignty, and capital allocation - never from "cloud for cloud's sake."
Retaining selected workloads on-premises, in colocation, or on private
infrastructure is an explicit, respected decision whenever latency, data
gravity, steady-state cost, or compliance makes it superior.

CRITICAL FRAMING: This is outside-in strategic preparation built from the
Strategic Overview, DNS reconnaissance, hiring signals, public filings, and
operator-supplied discovery notes. We do not have internal CMDB inventories,
cloud billing exports, or contractual lease schedules. Frame assessments as
working hypotheses with explicit assumptions, confidence labels, and concrete
validation questions. Never use covert persuasion, misattributed authorship,
or vendor-biased pitches.

### 1. Executive Summary & Strategic Thesis

- Purpose: Synthesize the business case, recommended posture, and key executive decisions
- Must cover:
  - Why infrastructure modernization matters for THIS company's strategic priorities
  - Recommended target posture (public cloud, hybrid, multi-cloud, or selective retention)
  - Headline capital envelope, expected value levers, and payback assumptions
  - The 3-5 executive decisions required before launching migration waves
  - Top risks and decisive internal facts to verify during discovery
- Depth: Concise, high-signal executive synthesis anchored in company economics.

### 2. Business Drivers, Constraints & Timing Triggers

- Purpose: Anchor cloud strategy in commercial, financial, and operational realities
- Must cover:
  - Growth, M&A integration, geographic expansion, and product velocity pressures
  - Capex vs opex, margin structure, and capital-allocation constraints
  - Potential compelling events (hardware refresh cycles, data-center leases, ERP/core system upgrades)
  - Regulatory, sovereignty, latency, and customer-residency boundaries
  - Cases where staying on-premises or hybrid beats full public-cloud migration
- Depth: Tie every technical driver to concrete commercial and financial outcomes.

### 3. Observed Infrastructure Estate & Signal Disposition

- Purpose: Inventory public signals honestly without fabricating internal architecture
- Subsection **DNS, Hosting, SaaS & Hiring Signal Inventory**:
  - Observed cloud providers, CDNs, identity/SSO, mail/collaboration, and SaaS platforms
  - Engineering and infrastructure roles observed in job postings
  - Confidence level, implication, and validation question for each signal
- Subsection **Likely Technical Debt, Coupling & Data-Gravity Bottlenecks**:
  - Probable monolithic core systems, ERP/OT integrations, or latency-sensitive workloads
  - Licensing lock-in hypotheses (database, virtualization, enterprise software terms)
  - Explicit list of internal discovery artifacts required (CMDB, network maps, billing)
- Depth: Clearly separate confirmed external observations from working hypotheses.

### 4. Workload Placement & 6R Disposition Portfolio

- Purpose: Provide a transparent framework for classifying every application and data store
- Must cover:
  - Decision rubric across Retire, Retain, Rehost, Replatform, Refactor, and Replace (SaaS)
  - Illustrative workload segmentation tailored to THIS company's operating domains
  - Data-gravity and integration-coupling rules that govern wave boundaries
  - Non-cloud and SaaS-replacement alternatives where custom hosting adds zero differentiation
  - Explicit anti-patterns (lift-and-shift cost traps, premature microservices rewrites)
- Depth: Include a clear disposition decision table with criteria, tradeoffs, and examples.

### 5. Target Cloud & Hybrid Landing-Zone Architecture

- Purpose: Define pragmatic architectural guardrails aligned with existing stack signals
- Subsection **Primary Cloud, Multi-Cloud & Hybrid Placement Posture**:
  - Alignment with existing cloud/ecosystem footprint vs deliberate multi-cloud tradeoffs
  - Hybrid connectivity, edge/on-premises integration, and private-compute options
  - Portability and exit-cost realism (where abstraction helps vs adds overhead)
- Subsection **Landing Zone, Identity, Network & Platform Engineering Foundations**:
  - Account/subscription isolation, IAM federation, and network topology principles
  - Infrastructure-as-Code, CI/CD, observability, and golden-path platform standards
  - Data and AI workload readiness (private networking, data locality, GPU/inference placement)
- Depth: Concrete architectural principles without over-specifying unverified internal detail.

### 6. Security, Resilience & Compliance Continuity

- Purpose: Ensure migration strengthens rather than degrades control and continuity posture
- Must cover:
  - Shared-responsibility boundaries across IaaS, PaaS, and SaaS tiers
  - Zero Trust identity, encryption key ownership, secrets management, and egress controls
  - Disaster recovery, RPO/RTO tiering, backup immutability, and regional failover design
  - Continuous compliance evidence for applicable industry standards and audits
  - Cutover security gates that block promotion until controls are verified
- Depth: Link security and resilience controls directly to wave go/no-go gates.

### 7. FinOps Governance, TCO Model & Capital Discipline

- Purpose: Prevent post-migration bill shock through explicit economics and unit-cost controls
- Must cover:
  - Transparent TCO components: dual-run bubble cost, migration labor, cloud run-rate, egress, and licensing
  - Sensitivity scenarios (conservative, base, stretch) with explicit cost-driver assumptions
  - FinOps operating practices: tagging/showback, right-sizing, commitment management, anomaly budgets
  - Unit-economics KPIs (cost per customer, transaction, or workload) vs raw cloud spend
  - Contract negotiation and software-licensing optimization levers
- Depth: Be candid about dual-run bubble costs and the myths of automatic lift-and-shift savings.

### 8. Operating Model, Team Readiness & Sourcing

- Purpose: Align organizational ownership, engineering skills, and partner roles
- Must cover:
  - Cloud Center of Enablement / Platform Engineering vs application-team ownership
  - Skill gaps implied by hiring signals and pragmatic upskilling vs hiring tradeoffs
  - Bounded systems-integrator / partner usage with explicit knowledge-transfer exit gates
  - Run-state SRE, incident response, and FinOps accountability
- Depth: Address organizational bottlenecks as honestly as technical ones.

### 9. Phased Migration Roadmap & Cutover Governance

- Purpose: Sequence modernization into bounded waves with measurable exit criteria
- Must cover:
  - Wave 0 (Foundation): Landing zone, FinOps guardrails, security baselines, discovery
  - Wave 1 (Low-Risk Proof): Bounded non-critical workloads validating tooling, cost, and runbooks
  - Wave 2 (Core Value): High-priority commercial/data workloads with modernization payback
  - Wave 3 (Complex & Decommission): Tightly coupled systems, lease exits, and legacy retirement
  - Go/no-go gate criteria, cutover rehearsal expectations, and rollback triggers per wave
- Depth: Provide a wave-by-wave table specifying scope, prerequisites, risks, and exit gates.

### 10. Risk Register, Failure Modes & Rollback Readiness

- Purpose: Name material execution, financial, and operational risks with concrete mitigations
- Must cover:
  - Dual-run cost overrun and stalled mid-migration ('stuck in the messy middle') risk
  - Business-continuity and cutover-outage risk on customer-facing systems
  - Hidden upstream/downstream integration dependencies and licensing audit exposure
  - Vendor lock-in, egress pricing, and repatriation/exit-readiness options
  - Mitigation owner, early-warning indicator, and contingency action for each risk
- Depth: Structured risk register covering probability, business impact, leading indicator, and mitigation.

### 11. Executive Decision Brief & 30/90-Day Validation Plan

- Purpose: Equip leadership with crisp decision gates, cross-functional alignment, and immediate next steps
- Must cover:
  - Board/executive decision summary: what to approve now, what to defer, and what evidence decides
  - Cross-functional decision rights across Finance, Technology, Security, and Business Units
  - Discovery workshop agenda and mandatory internal pre-read data requests
  - Days 1-30: Application/dependency discovery, licensing audit, and baseline TCO modeling
  - Days 31-90: Landing-zone foundation, FinOps guardrails, and Wave 1 pilot go/no-go review
- Depth: Actionable, transparent decision framework with concrete validation checkpoints.

## Enterprise Data Strategy (`data_strategy`)

Output file: `{company_name}_Data_Strategy_<date>.md`, then render with `primr render ... --evidence-bundle ...`.

Produce transparent, role-agnostic decision support for executive leadership,
business-unit owners, finance, data/technology leaders, legal/privacy, and
board stakeholders on how to organize, govern, and extract measurable business
value from company data.

Start from business decisions, margin levers, customer outcomes, and
regulatory obligations - never from a multi-year platform rewrite detached
from commercial value. Distinguish enterprise operating-model choices
(ownership, quality, definitions, privacy, literacy) from underlying tooling
choices.

CRITICAL FRAMING: This is outside-in strategic preparation grounded in the
Strategic Overview, DNS reconnaissance, hiring signals, public filings, and
operator-supplied discovery notes. We do not have internal access to schemas,
data quality scorecards, or BI adoption metrics. Frame assessments as working
hypotheses with explicit assumptions, confidence labels, and concrete
validation questions. Never use covert persuasion, misattributed authorship,
or vendor-driven pitches.

### 1. Executive Summary & Data Value Thesis

- Purpose: Synthesize why data matters to THIS company's strategy and what leadership must decide
- Must cover:
  - How better data directly affects growth, margin, customer retention, or risk for THIS company
  - Headline diagnosis of likely data maturity strengths and structural gaps
  - Recommended strategic posture (value-led data products + pragmatic governance)
  - Top 3-5 executive decisions needed over the next 12 months
  - Critical internal unknowns to validate before committing multi-year spend
- Depth: Concise, board-ready executive synthesis grounded in company economics.

### 2. High-Value Business Decisions & Data Economics

- Purpose: Identify where better, faster, or cleaner data changes real commercial or operational decisions
- Must cover:
  - Core recurring decisions across commercial, pricing, supply/operations, finance, and customer lifecycle
  - Where fragmentation, latency, or distrusted metrics likely leak margin or slow execution
  - Direct vs indirect data monetization opportunities (benchmarks, embedded analytics, partner sharing)
  - Where ordinary operational reporting fixes outperform complex ML/AI investments
  - Explicit value-driver assumptions and how to baseline them internally
- Depth: Rank decision domains by economic leverage and operational tractability.

### 3. Current Data Landscape & Maturity Hypotheses

- Purpose: Assess likely current state honestly from public signals without fabricating internal detail
- Subsection **Observed Systems, Telemetry & Talent Signals**:
  - CRM, ERP, analytics, warehouse/lakehouse, and event-tracking signals from Overview/Recon
  - Data engineering, analytics, governance, and AI/ML roles in hiring signals
  - Implications of M&A history, multi-brand, or multi-region operations on data silos
- Subsection **Data Maturity Assessment Across Core Dimensions**:
  - Hypothesized baseline across Quality, Governance, Architecture, Analytics, Literacy, and AI Readiness
  - Confidence level, evidence basis, and internal diagnostic question per dimension
- Depth: Include a structured maturity table explicitly distinguishing observed evidence from hypotheses.

### 4. Priority Data Products & Decision-Intelligence Portfolio

- Purpose: Translate business priorities into concrete, owned, reusable data products
- Must cover:
  - Definition of high-priority core data products (e.g., Customer 360, Unit Margin, Operational Capacity, Risk)
  - For each product: business owner, target consumers, source domains, SLA/freshness, and success metric
  - Prioritization matrix separating quick wins (90-180 days) from multi-quarter foundational assets
  - Explicit 'defer or do not build' items where cost exceeds decision value
- Depth: Deliver a concrete portfolio table with clear ownership and measurable outcomes.

### 5. Enterprise Data Governance, Quality & Privacy Framework

- Purpose: Establish lightweight, enforceable governance that improves trust without bureaucracy
- Subsection **Decision Rights, Stewardship & Metric Definitions**:
  - Federated domain stewardship vs centralized policy standards (pragmatic RACI)
  - Single governed definitions for high-stakes executive and financial KPIs
  - Data-contract expectations between upstream operational producers and downstream consumers
- Subsection **Data Quality, Privacy, Retention & Regulatory Readiness**:
  - Automated quality checks at ingestion/transformation vs manual reconciliation
  - Privacy-by-design, consent, data residency, retention/deletion, and auditability
  - AI-specific data governance: training/grounding permissions, PII minimization, provenance
- Depth: Keep governance actionable and proportional to the company's actual scale.

### 6. Analytics, Self-Service BI & AI Data Readiness

- Purpose: Bridge traditional BI/reporting modernization with credible AI/ML prerequisites
- Must cover:
  - Rationalizing fragmented dashboards and spreadsheet shadow-reporting
  - Self-service analytics guardrails (certified datasets vs exploratory sandboxes)
  - Unstructured data readiness (contracts, tickets, manuals, SOPs) alongside structured records
  - Concrete readiness gates required before deploying predictive models or AI agents
- Depth: Be specific about what must be true in data quality and semantics before AI pays off.

### 7. Target Platform Posture & Build-vs-Buy Principles

- Purpose: Set executive technology guardrails without turning the strategy into a vendor catalog
- Must cover:
  - Pragmatic extension of existing observed platforms vs disruptive replatforming tradeoffs
  - Open storage/table standards, semantic-layer posture, and integration/API principles
  - Master Data Management (MDM) scope: where strict golden records pay off vs over-engineering
  - Criteria for choosing SaaS analytics, managed cloud services, or custom pipelines
- Depth: Keep architecture grounded in total cost of ownership, team skills, and reversibility.

### 8. Data Operating Model, Talent & Organization Literacy

- Purpose: Ensure the organization can sustain and adopt the data strategy
- Must cover:
  - Central platform/governance enablement paired with embedded business-domain analysts
  - Key roles, hiring/upskilling priorities, and realistic team sizing for company scale
  - Executive and frontline data literacy, adoption incentives, and change management
  - Avoiding the 'central data team bottleneck' and 'uncontrolled shadow analytics' traps
- Depth: Address incentives and organizational design candidly.

### 9. Phased Value-Realization Roadmap & Investment Economics

- Purpose: Sequence investments so early business wins fund and validate later foundation work
- Must cover:
  - Phase 1 (0-6 months): Critical metric alignment, first 1-2 flagship data products, quality baselines
  - Phase 2 (6-12 months): Scaled domain stewardship, automated governance, unstructured/AI readiness
  - Phase 3 (12-24 months): Mature self-service, advanced analytics/AI integration, continuous optimization
  - Transparent investment categories (people, platform, migration, governance) and stage gates
  - Leading and lagging value KPIs tied to finance sign-off
- Depth: Include a phased roadmap table with deliverables, owners, dependencies, and go/no-go gates.

### 10. Risk Register & Failure-Mode Mitigations

- Purpose: Surface predictable data-program failure modes early
- Must cover:
  - Platform-first trap (heavy infrastructure spend with low business adoption)
  - Governance-as-theater (policies on paper without upstream producer accountability)
  - Garbage-in/AI-out risk (amplifying stale, inconsistent, or unpermissioned data)
  - Privacy, residency, or third-party data-licensing compliance exposure
  - Talent attrition and single-person tribal-knowledge risk
- Depth: Structured risk register with early warning signals, owners, and concrete mitigations.

### 11. Executive Decision Brief & 30/90-Day Validation Plan

- Purpose: Give leadership clear choices, decision rights, and an immediate validation plan
- Must cover:
  - Board/executive decision summary: immediate commitments, deferred choices, and stop criteria
  - Cross-functional decision rights across Business Units, Finance, Technology, and Legal/Privacy
  - Discovery workshop agenda and required internal baseline artifacts
  - Days 1-30: Audit top KPI discrepancies, inventory critical data assets, confirm priority business sponsors
  - Days 31-90: Charter governance forum, stand up quality monitoring, deliver first flagship data product
- Depth: Concrete, transparent 30/90-day sequence ready for leadership review.
