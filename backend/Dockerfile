FROM public.ecr.aws/lambda/python:3.12

WORKDIR ${LAMBDA_TASK_ROOT}

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY atithi_solver ./atithi_solver

ENV STORAGE_BACKEND=dynamodb
ENV AUTH_MODE=cognito
ENV SOLVER_BUDGET_SECONDS=20

CMD ["app.main.handler"]
