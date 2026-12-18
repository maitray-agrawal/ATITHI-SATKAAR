PRODUCT
ATITHI-SATKAAR (अतिथि-सत्कार)
Winter Event Resilience & Intelligent Seating System
When the plan breaks, fix the problem, not the entire plan.
Use this name in the UI, README, write-up and video.
Use atithi-satkaar for the repository and resource names.
Hackathon track: Shaadi Seating Solver.

SCALE
400 guests, 42 tables, 10 seats each (420 seats).

STACK
React + TypeScript + Vite on Amplify Hosting
API Gateway HTTP API
Lambda container image: FastAPI + OR-Tools CP-SAT
DynamoDB, Cognito, CloudWatch, AWS SAM

DOMAIN
Guest: id, family_id, needs_warmth, needs_accessible_seat,
  incompatible_with, state (ASSIGNED, CHECKED_IN, SEATED,
  CANCELLED)
Table: id, heater_zone (A, B or none), accessible_seat_count
Warm table: belongs to a heater zone that is working.
Block: a family that sits together. Split families above 10.
Locked: CHECKED_IN or SEATED. A locked guest fixes the block's
  table. Only a planner can unlock, one guest at a time.
Moved: an existing guest whose table or seat changes.

SOLVER
Stage 1 (CP-SAT): x[block, table].
Hard: each block on exactly one table; capacity; incompatible
blocks apart; accessible demand <= accessible seats per table;
locked blocks stay.
Stage 2: deterministic seat matching. Unmoved guests keep
their seat.

OBJECTIVES, solved in order, each fixing the previous result
Initial: (1) fewest warmth-needing guests at cold tables,
  (2) fewest preference penalties.
Repair: (1) fewest warmth-needing guests at cold tables,
  (2) fewest existing guests moved,
  (3) fewest preference penalties.
Any unlocked block may move if a swap needs it.

USP: USHER RUN SHEET
For each moved family show from table, to table, reason, and a
short English and Hindi message with a copy button. Use fixed
templates and real solver output. No AI, no sending, no PDF.

RULES
Total solver budget 20 s. Report status for every stage:
OPTIMAL, FEASIBLE, INFEASIBLE or UNKNOWN.
Never break a hard constraint. Never overwrite a valid plan
with a failed one. Never fake a result, metric or deployment.
Synthetic guest data only.
Ask before deploying, changing IAM, deleting anything or
creating a paid resource.
No chatbot, drag-and-drop, PDF export, S3, Redis, Kafka,
Kubernetes or microservices.
